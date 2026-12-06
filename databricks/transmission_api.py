import json
from pathlib import Path

from flask import Blueprint, request

from api_retrieval import retrieve_triumph_records, save_retrieved_records
from model_editor import validation_error

transmissions = Blueprint("transmissions", __name__)
TABLE = "transmission"
IDENTITY = ("transmission_id", "direction")


def normalize_transmissions(payload):
    entries = payload.get("transmissions") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise ValueError("The API response must contain a transmissions array.")
    pagination = {key: payload[key] for key in ("results_per_page", "current_page", "page_count")}
    if (any(type(value) is not int for value in pagination.values())
            or pagination["results_per_page"] < 1
            or pagination["current_page"] < 1
            or pagination["page_count"] < 0
            or pagination["current_page"] > max(1, pagination["page_count"])
            or (entries and pagination["page_count"] == 0)):
        raise ValueError("Invalid transmission pagination.")

    records = []
    for entry in entries:
        identifier = entry["transmission_id"]
        if type(identifier) not in (int, str):
            raise ValueError("Invalid transmission ID.")
        record = {"transmission_id": str(identifier), "direction": "inbound"}
        for source, target in (("type", "record_type"), ("created_at", "transmitted_at"),
                               ("load_documents", "load_documents")):
            if source in entry:
                record[target] = entry[source]
        documents = record.get("load_documents", [])
        if isinstance(documents, list) and documents:
            load_ids = {(document.get("load") or {}).get("external_id") for document in documents}
            if len(load_ids) == 1 and (load_id := next(iter(load_ids))):
                record["record_tms_id"] = load_id
        if validation_error({"$ref": "#/$defs/transmission"}, record):
            raise ValueError("Invalid transmission record.")
        records.append(record)
    return {"records": records, **pagination}


@transmissions.get("/api/transmissions/sample")
def sample_transmissions():
    fixture = Path(__file__).with_name("fixtures") / "transmissions.json"
    return normalize_transmissions(json.loads(fixture.read_text(encoding="utf-8")))


@transmissions.get("/api/transmissions/retrieve")
def retrieve_transmissions(connect=None):
    raw_page = request.args.get("page")
    page = request.args.get("page", type=int)
    if raw_page is not None and (page is None or not 1 <= page <= 2**31 - 1):
        return {"error": "Page must be a positive integer."}, 400

    def normalize(payload):
        result = normalize_transmissions(payload)
        return save_retrieved_records(connect, TABLE, IDENTITY, result) if connect else result

    params = {"current_page": page} if page is not None else None
    return retrieve_triumph_records("/transmissions/list", {}, normalize, "transmissions", params=params)
