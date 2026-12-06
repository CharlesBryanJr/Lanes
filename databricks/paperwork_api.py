import json
from pathlib import Path

from flask import Blueprint

from api_retrieval import retrieve_triumph_records, save_retrieved_records
from model_editor import validation_error

paperwork = Blueprint("paperwork", __name__)
TABLE = "paperwork_submissions"
IDENTITY = ("submission_id", "document_reference")
DOCUMENT_TYPES = {"invoice", "rate_confirmation", "bill_of_lading", "lumper"}


def submission_id(submission):
    identifier = submission.get("external_id") or submission.get("id")
    return str(identifier) if identifier is not None else ""


def normalize_updates(payload):
    updates = payload.get("updates") if isinstance(payload, dict) else None
    if not isinstance(updates, list):
        raise ValueError("The API response must contain an updates array.")

    records = []
    skipped = 0
    for update in updates:
        documents = update.get("documents") or []
        submissions_with_documents = set()
        pairs = []
        for document in documents:
            submission = document.get("submission") or {}
            identifier = submission_id(submission)
            if identifier:
                submissions_with_documents.add(identifier)
                pairs.append((identifier, document))
        for submission in update.get("submissions") or []:
            identifier = submission_id(submission)
            if identifier and identifier not in submissions_with_documents:
                submissions_with_documents.add(identifier)
                pairs.append((identifier, {}))

        if not pairs:
            skipped += 1
            continue
        load = update.get("load") or {}
        for identifier, document in pairs:
            document_type = document.get("type")
            shipments = document.get("shipments") or load.get("shipments") or []
            record = {
                "submission_id": identifier,
                "document_type": document_type if document_type in DOCUMENT_TYPES else "other",
                "load_tms_id": load.get("external_id"),
                "shipment_tms_id": shipments[0].get("external_id") if len(shipments) == 1 else None,
                "document_reference": str(document["id"]) if document.get("id") is not None else None,
                "file_name": document.get("file_name"),
                "submitted_at": document.get("received_at") or update.get("created_at"),
                "status": update.get("type"),
            }
            record = {key: value for key, value in record.items() if value is not None}
            error = validation_error({"$ref": "#/$defs/paperwork_submissions"}, record)
            if error:
                raise ValueError("An update could not be mapped to a valid paperwork submission.")
            records.append(record)
    return {"records": records, "updates_read": len(updates), "updates_skipped": skipped}


@paperwork.get("/api/paperwork-submissions/sample")
def sample_submissions():
    fixture = Path(__file__).with_name("fixtures") / "paperwork_updates.json"
    return normalize_updates(json.loads(fixture.read_text(encoding="utf-8")))


@paperwork.get("/api/paperwork-submissions/retrieve")
def retrieve_submissions(connect=None):
    def normalize(payload):
        result = normalize_updates(payload)
        return save_retrieved_records(connect, TABLE, IDENTITY, result) if connect else result

    return retrieve_triumph_records("/paperwork_submissions/list", {}, normalize, "paperwork")
