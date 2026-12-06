"""Query payout and invoice-draft reports and store their returned records."""
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from flask import Blueprint, render_template, request
from jsonschema import Draft202012Validator

from api_retrieval import retrieve_triumph_records, save_retrieved_records
from model_editor import validation_error

payment_queries = Blueprint("payment_queries", __name__)


@dataclass(frozen=True)
class Report:
    title: str
    date_prefix: str
    response_key: str
    endpoint: str
    schema: str
    table: str
    identity: str
    subitems: dict
    example_dates: tuple
    model: str | None = None


REPORTS = {
    "payouts": Report("Payouts", "payout", "payouts", "/payouts/list", "payouts", "payouts", "payout_id",
                      {"invoices_and_credit_notes": ("id", "tms_id")},
                      ("2020-03-17T22:47:39.030Z", "2020-03-18T22:47:39.030Z")),
    "invoice-drafts": Report("Invoice Drafts", "draft", "invoice_drafts", "/drafts/list", "Draft_tp", "model_records", "id",
                             {"advances": ("transaction_id", "tms_id"), "invoices": ("id", "tms_id"),
                              "credit_notes": ("id", "tms_id")},
                             ("2019-12-20T10:55:53.247-06:00", "2019-12-20T11:55:53.247-06:00"),
                             model="Draft_tp"),
}


def query_filters(body, report):
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object with query filters.")
    start_key, end_key = (f"{report.date_prefix}_date_{bound}" for bound in ("from", "to"))
    start, end = body.get(start_key), body.get(end_key)
    checker = Draft202012Validator.FORMAT_CHECKER
    if not all(isinstance(value, str) and checker.conforms(value, "date-time") for value in (start, end)):
        raise ValueError("Enter start and end timestamps with a timezone.")
    try:
        start_time, end_time = (datetime.fromisoformat(value.upper().replace("Z", "+00:00"))
                                for value in (start, end))
    except ValueError as error:
        raise ValueError("Enter start and end timestamps with a timezone.") from error
    if start_time.utcoffset() is None or end_time.utcoffset() is None:
        raise ValueError("Enter start and end timestamps with a timezone.")
    if start_time > end_time:
        raise ValueError("The start date must be on or before the end date.")
    division = body.get("division")
    if division is not None and not isinstance(division, str):
        raise ValueError("Division must be text or null.")

    def pagination(values):
        if values is None:
            values = {}
        if not isinstance(values, dict):
            raise ValueError("Sub-item pagination must be an object or null.")
        page, size = values.get("page"), values.get("page_size")
        if page is not None and (type(page) is not int or page < 0):
            raise ValueError("Page must be null or an integer of at least 0.")
        if size is not None and (type(size) is not int or size < 1):
            raise ValueError("Page size must be null or a positive integer.")
        return {"page": page, "page_size": size}

    return {start_key: start, end_key: end, "division": division, **pagination(body),
            "sub_item_pagination": pagination(body.get("sub_item_pagination"))}


def normalize_report(payload, report):
    records = payload.get(report.response_key) if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ValueError("Missing report records.")
    for record in records:
        identifier = record.get(report.identity) if isinstance(record, dict) else None
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("A report record is missing its ID.")
        if validation_error({"$ref": f"#/$defs/{report.schema}"}, record):
            raise ValueError("A report record does not match its model.")
    result = {"records": records}
    if "invoice_draft_count" in payload:
        result["total"] = payload["invoice_draft_count"]
    return result


def merge_report_pages(current, incoming, subitems):
    result = {**current, **incoming}
    for field, keys in subitems.items():
        if field not in incoming:
            continue
        items = list(current.get(field) or [])
        def identifier(item):
            if not isinstance(item, dict):
                return None
            return next(((key, item[key]) for key in keys if item.get(key)), None)

        positions = {key: i for i, item in enumerate(items) if (key := identifier(item)) is not None}
        for new in incoming[field]:
            key = identifier(new)
            if key is None:
                if new not in items:
                    items.append(new)
            elif key in positions:
                i = positions[key]
                items[i] = {**items[i], **new}
            else:
                positions[key] = len(items)
                items.append(new)
        result[field] = items
    return result


def create_payment_queries(connect):
    @payment_queries.get("/payouts", defaults={"report_name": "payouts"})
    @payment_queries.get("/invoice-drafts", defaults={"report_name": "invoice-drafts"})
    def report_page(report_name):
        report = REPORTS[report_name]
        return render_template("payment_query.html", report=report, report_name=report_name)

    def persist(report, result):
        return save_retrieved_records(
            connect, report.table, (report.identity,), result, model=report.model,
            merge=lambda current, incoming: merge_report_pages(current, incoming, report.subitems),
        )

    @payment_queries.route("/api/payment-queries/<report_name>/sample", methods=["GET", "POST"])
    def sample(report_name):
        report = REPORTS.get(report_name)
        if report is None:
            return {"error": "Report not found."}, 404
        fixture = Path(__file__).with_name("fixtures") / f"{report.response_key}.json"
        result = normalize_report(json.loads(fixture.read_text(encoding="utf-8")), report)
        if request.method == "POST":
            if not request.is_json:
                return {"error": "Send the request as JSON."}, 415
            result = persist(report, result)
        return result

    @payment_queries.post("/api/payment-queries/<report_name>/retrieve")
    def retrieve(report_name):
        report = REPORTS.get(report_name)
        if report is None:
            return {"error": "Report not found."}, 404
        if not request.is_json:
            return {"error": "Send the request as JSON."}, 415
        try:
            query = query_filters(request.get_json(silent=True), report)
        except ValueError as error:
            return {"error": str(error)}, 400
        return retrieve_triumph_records(
            report.endpoint, query,
            lambda payload: persist(report, normalize_report(payload, report)),
            report.title.lower(),
        )

    return payment_queries
