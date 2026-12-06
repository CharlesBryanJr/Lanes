"""Triumph authentication and request disposition checks with Lakebase history."""
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from flask import Blueprint, jsonify, render_template, request
from psycopg.types.json import Jsonb

from api_retrieval import MAX_RESPONSE_BYTES, NoRedirects
from triumph_signing import SigningConfigurationError, configured_endpoint, sign_request


def signed_diagnostic(path, payload):
    upstream = Request(
        configured_endpoint(path),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    sign_request(upstream)
    return upstream


def create_triumph_diagnostics(connect):
    diagnostics = Blueprint("triumph_diagnostics", __name__)

    @diagnostics.get("/triumph-auth", defaults={"auth_test": True})
    @diagnostics.get("/request-dispositions", defaults={"auth_test": False})
    def page(auth_test):
        return render_template("triumph_diagnostics.html", auth_test=auth_test)

    @diagnostics.route("/api/triumph/auth-test", methods=["GET", "POST"])
    def auth_test():
        if request.method == "GET":
            with connect() as db:
                rows = db.execute("""
                    SELECT checked_at, request_id, endpoint, http_status, outcome
                    FROM charlestms.triumph_auth_tests ORDER BY id DESC LIMIT 50
                """).fetchall()
            return history_response(rows)
        if not request.is_json:
            return {"error": "Send the check as JSON."}, 415
        try:
            upstream = signed_diagnostic("/auth_test", {})
        except SigningConfigurationError as error:
            return {"error": str(error)}, 503
        except (ValueError, TypeError):
            return {"error": "Configure the Triumph HTTPS origin."}, 503

        status = None
        outcome = "unavailable"
        try:
            with build_opener(NoRedirects()).open(upstream, timeout=10) as response:
                status = response.status
                if 200 <= status < 300:
                    outcome = "passed"
        except HTTPError as error:
            status = error.code
            if status in (401, 403):
                outcome = "rejected"
        except (URLError, OSError, HTTPException):
            pass
        request_id = upstream.get_header("Request-id")
        with connect() as db:
            db.execute("""
                INSERT INTO charlestms.triumph_auth_tests (request_id, endpoint, http_status, outcome)
                VALUES (%s, %s, %s, %s)
            """, (request_id, upstream.full_url, status, outcome))
        return {"request_id": request_id, "http_status": status, "outcome": outcome}

    @diagnostics.route("/api/triumph/request-dispositions", methods=["GET", "POST"])
    def request_dispositions():
        if request.method == "GET":
            with connect() as db:
                rows = db.execute("""
                    SELECT checked_at, lookup_request_id, request_id, endpoint, status, details
                    FROM charlestms.triumph_request_dispositions ORDER BY id DESC LIMIT 50
                """).fetchall()
                saved_requests = db.execute("""
                    SELECT request_id, recorded_at, source
                    FROM (
                        SELECT DISTINCT ON (request_id) request_id, recorded_at, source
                        FROM (
                            SELECT details->>'transmission_id' AS request_id, updated_at AS recorded_at,
                                   'Outbound request' AS source, 1 AS source_order
                            FROM charlestms.transmission
                            WHERE details->>'direction' = 'outbound'
                            UNION ALL
                            SELECT request_id::text, checked_at, 'Auth test', 2
                            FROM charlestms.triumph_auth_tests
                            UNION ALL
                            SELECT request_id, checked_at, 'Previous lookup', 3
                            FROM charlestms.triumph_request_dispositions
                        ) AS candidates
                        WHERE request_id IS NOT NULL AND request_id <> ''
                        ORDER BY request_id, source_order, recorded_at DESC
                    ) AS recent_requests
                    ORDER BY recorded_at DESC, request_id LIMIT 50
                """).fetchall()
            return history_response(rows, saved_requests=saved_requests)
        if not request.is_json:
            return {"error": "Send request IDs as JSON."}, 415
        body = request.get_json(silent=True)
        ids = body.get("request_ids") if isinstance(body, dict) else None
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 100
                or any(not isinstance(value, str) or not value.strip() or "\x00" in value for value in ids)):
            return {"error": "Enter between 1 and 100 nonempty request IDs."}, 400
        ids = list(dict.fromkeys(value.strip() for value in ids))
        try:
            upstream = signed_diagnostic("/request_dispositions/list", {"request_ids": ids})
        except SigningConfigurationError as error:
            return {"error": str(error)}, 503
        except (ValueError, TypeError):
            return {"error": "Configure the Triumph HTTPS origin."}, 503

        dispositions = {}
        error_message = None
        try:
            with build_opener(NoRedirects()).open(upstream, timeout=10) as response:
                payload = response.read(MAX_RESPONSE_BYTES + 1)
            if len(payload) > MAX_RESPONSE_BYTES:
                raise ValueError
            results = json.loads(payload)
            if not isinstance(results, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("request_id"), str)
                or not isinstance(item.get("status"), str) or not item["status"].strip()
                for item in results
            ):
                raise ValueError
            dispositions = {item["request_id"]: item for item in results}
        except HTTPError as error:
            if error.code != 404:
                error_message = f"Triumph returned HTTP {error.code} for the disposition lookup."
            else:
                # An absent or expired disposition is represented in history as not reported.
                error_message = None
        except (URLError, OSError, HTTPException, ValueError):
            error_message = "Could not retrieve the Triumph request dispositions."

        lookup_id = upstream.get_header("Request-id")
        records = []
        with connect() as db:
            for request_id in ids:
                details = dispositions.get(request_id)
                status = details["status"] if details else ("unavailable" if error_message else "not_reported")
                db.execute("""
                    INSERT INTO charlestms.triumph_request_dispositions
                        (lookup_request_id, request_id, endpoint, status, details)
                    VALUES (%s, %s, %s, %s, %s)
                """, (lookup_id, request_id, upstream.full_url, status, Jsonb(details) if details else None))
                records.append({"request_id": request_id, "status": status, "details": details})
        result = {"lookup_request_id": lookup_id, "records": records}
        if error_message:
            return {**result, "error": error_message}, 502
        return history_response(records, lookup_request_id=lookup_id)

    return diagnostics


def history_response(records, **extra):
    response = jsonify(records=records, **extra)
    response.cache_control.no_store = True
    return response
