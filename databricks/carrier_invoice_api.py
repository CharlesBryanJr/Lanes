"""Submit carrier invoices to Triumph sandbox and retain the request ID."""
import json
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
from uuid import UUID

from flask import Blueprint, render_template, request

from api_retrieval import MAX_RESPONSE_BYTES, NoRedirects, save_retrieved_records
from model_editor import validation_error
from triumph_signing import sign_request

SANDBOX = "https://sandbox.api.triumph.io"
UPSERT_PATH = "/carrier_invoice/upsert"
DISPOSITION_PATH = "/request_dispositions/list"
RECORD_TYPE = "carrier_invoice_upsert"


def signed_post(path, payload):
    upstream = Request(
        f"{SANDBOX}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    sign_request(upstream)
    return upstream


def create_carrier_invoices(connect):
    invoices = Blueprint("carrier_invoices", __name__)

    @invoices.get("/carrier-invoices")
    def invoice_page():
        return render_template("carrier_invoice.html", carrier_tms_id=request.args.get("carrier_tms_id", ""))

    @invoices.get("/api/carrier-invoices/sample")
    def sample():
        fixture = Path(__file__).with_name("fixtures") / "carrier_invoice.json"
        return json.loads(fixture.read_text(encoding="utf-8"))

    def save_transmission(record):
        save_retrieved_records(connect, "transmission", ("transmission_id", "direction"), {"records": [record]})

    @invoices.post("/api/carrier-invoices/submit")
    def submit():
        if not request.is_json:
            return {"error": "Send the invoice as JSON."}, 415
        invoice = request.get_json(silent=True)
        if not isinstance(invoice, dict):
            return {"error": "Send a JSON invoice object."}, 400
        for field in ("tms_id", "carrier_tms_id"):
            if not isinstance(invoice.get(field), str) or not invoice[field].strip():
                return {"error": f"Enter a value for {field}."}, 400
        error = validation_error({"$ref": "#/$defs/carrier_invoice"}, invoice)
        if error:
            return {"error": error}, 400
        try:
            upstream = signed_post(UPSERT_PATH, invoice)
        except (TypeError, ValueError):
            return {"error": "Configure the Triumph sandbox access ID and RSA private key."}, 503

        request_id = upstream.get_header("Request-id")
        transmission = {
            "transmission_id": request_id,
            "direction": "outbound",
            "destination": SANDBOX,
            "record_type": RECORD_TYPE,
            "record_tms_id": invoice["tms_id"],
            "status": "sending",
            "transmitted_at": datetime.now(timezone.utc).isoformat(),
        }
        save_retrieved_records(connect, "model_records", ("tms_id",), {"records": [invoice]}, model="carrier_invoice")
        save_transmission(transmission)
        try:
            with build_opener(NoRedirects()).open(upstream, timeout=10) as response:
                http_status = response.status
        except HTTPError as error:
            outcome = "rejected" if 400 <= error.code < 500 and error.code != 408 else "unconfirmed"
            save_transmission({**transmission, "status": outcome})
            return {"error": f"Triumph returned HTTP {error.code}.", "request_id": request_id, "status": outcome}, 502
        except (URLError, OSError, HTTPException):
            save_transmission({**transmission, "status": "unconfirmed"})
            return {"error": "The request outcome is unknown. Check its disposition before resending.",
                    "request_id": request_id, "status": "unconfirmed"}, 502

        save_transmission({**transmission, "status": "accepted"})
        return {"request_id": request_id, "status": "accepted", "upstream_status": http_status}, 202

    @invoices.post("/api/carrier-invoices/disposition")
    def disposition():
        if not request.is_json:
            return {"error": "Send the request ID as JSON."}, 415
        body = request.get_json(silent=True)
        request_id = body.get("request_id") if isinstance(body, dict) else None
        try:
            if not isinstance(request_id, str):
                raise ValueError
            request_id = str(UUID(request_id))
        except ValueError:
            return {"error": "Enter a valid request ID."}, 400

        with connect() as db:
            record = db.execute(
                """SELECT details FROM charlestms.transmission
                   WHERE details->>'transmission_id' = %s
                     AND details->>'record_type' = %s
                     AND details->>'direction' = 'outbound'""",
                (request_id, RECORD_TYPE),
            ).fetchone()
        if record is None:
            return {"error": "No carrier invoice request has that ID."}, 404
        try:
            upstream = signed_post(DISPOSITION_PATH, {"request_ids": [request_id]})
        except (TypeError, ValueError):
            return {"error": "Configure the Triumph sandbox access ID and RSA private key."}, 503
        try:
            with build_opener(NoRedirects()).open(upstream, timeout=10) as response:
                payload = response.read(MAX_RESPONSE_BYTES + 1)
            if len(payload) > MAX_RESPONSE_BYTES:
                raise ValueError("Disposition response exceeds the size limit.")
            results = json.loads(payload)
            if not isinstance(results, list):
                raise ValueError("Expected a list of request dispositions.")
            result = next((item for item in results if item.get("request_id") == request_id), None)
        except HTTPError as error:
            if error.code == 404:
                return {"request_id": request_id, "status": "not_reported"}
            return {"error": f"Triumph returned HTTP {error.code} for the disposition check."}, 502
        except (URLError, OSError, HTTPException, ValueError, AttributeError):
            return {"error": "Could not retrieve the Triumph request disposition."}, 502
        if result is None:
            return {"request_id": request_id, "status": "not_reported"}
        status = result.get("status")
        if not isinstance(status, str) or not status:
            return {"error": "Triumph returned a disposition without a status."}, 502
        save_transmission({**record["details"], "status": status})
        return {"request_id": request_id, "status": status}

    return invoices
