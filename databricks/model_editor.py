import json
from dataclasses import dataclass
from pathlib import Path

import psycopg
from flask import Blueprint, jsonify, request
from jsonschema import Draft202012Validator
from psycopg import sql
from psycopg.types.json import Jsonb

def load_schemas(directory):
    paths = sorted(directory.glob("*.json"))
    if not paths:
        raise ValueError(f"No schema files in {directory}")

    definitions = {}
    for path in paths:
        file_definitions = json.loads(path.read_text(encoding="utf-8"))["$defs"]
        if len(file_definitions) != 1:
            raise ValueError(f"{path.name} must contain exactly one schema definition")
        name, definition = next(iter(file_definitions.items()))
        if name in definitions:
            raise ValueError(f"Duplicate schema definition in {path.name}: {name}")
        definitions[name] = definition
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$defs": definitions}


SCHEMAS = load_schemas(Path(__file__).with_name("schemas"))
DEFINITIONS = SCHEMAS["$defs"]

# These fields remain queryable by the existing carrier and load workflows.
CORE_FIELDS = {
    "Carrier": ("carriers", ("name",)),
    "Load": ("loads", ("reference", "origin", "destination", "carrier_id")),
}

MODEL_LABELS = {
    "Carrier": "Dispatch carriers",
    "Load": "Dispatch loads",
    "carrier": "Carriers",
    "load": "Loads",
    "carrier_invoice": "Carrier invoices",
    "credit_note": "Credit notes",
    "drafts": "Drafts",
    "customer": "Customers",
    "shipment": "Shipments",
    "paperwork_submissions": "Paperwork submissions",
    "customer_invoice": "Customer invoices",
    "factor": "Factors",
    "transmission": "Transmissions",
    "Invoice_tp": "TriumphPay invoices",
    "Draft_tp": "TriumphPay drafts",
    "payouts": "Payouts",
    "user": "Legacy profiles",
    "postMessage": "Legacy posts",
}

DEDICATED_TABLES = (
    "customer", "shipment", "paperwork_submissions", "customer_invoice",
    "factor", "transmission", "payouts",
)

LEGACY_MODEL_NAMES = {
    "Carrier_tp": "carrier",
    "Load_tp": "load",
    "Invoice": "carrier_invoice",
    "CreditNotes": "credit_note",
    "InvoiceDraftTo": "drafts",
}


CORE_TEXT = {"type": "string", "minLength": 1, "maxLength": 100, "pattern": r"\S"}
CORE_SCHEMAS = {
    "Carrier": {"name": CORE_TEXT},
    "Load": {
        "reference": CORE_TEXT, "origin": CORE_TEXT, "destination": CORE_TEXT,
        "carrier_id": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
    },
}
# One source of truth for fields already represented in relational columns.
for model, fields in {"Carrier": ("name",), "Load": ("load_id",)}.items():
    for field in fields:
        DEFINITIONS[model]["properties"].pop(field)


def validator(schema):
    return Draft202012Validator(
        {**SCHEMAS, **schema}, format_checker=Draft202012Validator.FORMAT_CHECKER
    )


def validation_error(schema, value):
    error = next(validator(schema).iter_errors(value), None)
    if error:
        path = ".".join(map(str, error.absolute_path))
        return f"{path}: {error.message}" if path else error.message
    return None


@dataclass(frozen=True)
class RecordStore:
    table: str
    fields: tuple[str, ...]
    model: str | None = None

    def where(self, record_id=None):
        clauses = []
        values = []
        if self.model:
            clauses.append(sql.SQL("model = %s"))
            values.append(self.model)
        if record_id is not None:
            clauses.append(sql.SQL("id = %s"))
            values.append(record_id)
        if not clauses:
            return sql.SQL(""), values
        return sql.SQL(" WHERE ") + sql.SQL(" AND ").join(clauses), values

    def read(self, db, record_id=None, before=None):
        where, values = self.where(record_id)
        if before is not None:
            where += sql.SQL(" AND id < %s" if where.as_string() else " WHERE id < %s")
            values.append(before)
        columns = sql.SQL(", ").join(map(sql.Identifier, ("id", *self.fields, "details")))
        statement = sql.SQL("SELECT {} FROM charlestms.{}{} ORDER BY id DESC LIMIT 51").format(
            columns, sql.Identifier(self.table), where
        )
        return db.execute(statement, values).fetchall()

    def save(self, db, details, core, record_id):
        fields = [*self.fields, "details"]
        values = [*(core[field] for field in self.fields), Jsonb(details)]
        table = sql.Identifier(self.table)
        if record_id is None:
            if self.model:
                fields.append("model")
                values.append(self.model)
            statement = sql.SQL("INSERT INTO charlestms.{} ({}) VALUES ({}) RETURNING id").format(
                table, sql.SQL(", ").join(map(sql.Identifier, fields)),
                sql.SQL(", ").join(sql.Placeholder() for _ in fields),
            )
        else:
            where, filters = self.where(record_id)
            assignments = [sql.SQL("{} = %s").format(sql.Identifier(field)) for field in fields]
            if not self.fields:
                assignments.append(sql.SQL("updated_at = now()"))
            statement = sql.SQL("UPDATE charlestms.{} SET {}{} RETURNING id").format(
                table, sql.SQL(", ").join(assignments), where
            )
            values.extend(filters)
        return db.execute(statement, values).fetchone()


def create_editor(connect):
    editor = Blueprint("model_editor", __name__)
    stores = {name: RecordStore("model_records", (), name) for name in MODEL_LABELS}
    stores.update({name: RecordStore(table, fields) for name, (table, fields) in CORE_FIELDS.items()})
    stores.update({name: RecordStore(name, ()) for name in DEDICATED_TABLES})

    @editor.get("/api/model-schemas")
    def schemas():
        return jsonify({"definitions": DEFINITIONS, "core": CORE_SCHEMAS})

    @editor.get("/api/models/<model>")
    @editor.get("/api/models/<model>/<int:record_id>")
    def model_records(model, record_id=None):
        model = LEGACY_MODEL_NAMES.get(model, model)
        if model not in stores:
            return {"error": "Unknown model."}, 404
        before = request.args.get("before", type=int) if record_id is None else None
        if before is not None and not 1 <= before <= 2**63 - 1:
            return {"error": "Invalid page cursor."}, 400
        with connect() as db:
            rows = stores[model].read(db, record_id, before)
        if record_id is not None:
            return (rows[0] if rows else ({"error": "Record not found."}, 404))
        return {"records": rows[:50], "next": rows[49]["id"] if len(rows) > 50 else None}

    @editor.post("/api/models/<model>")
    @editor.put("/api/models/<model>/<int:record_id>")
    def save_record(model, record_id=None):
        model = LEGACY_MODEL_NAMES.get(model, model)
        if model not in stores:
            return {"error": "Unknown model."}, 404
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return {"error": "Send a JSON object."}, 400

        details = body.get("details")
        error = validation_error({"$ref": f"#/$defs/{model}"}, details)
        if error:
            return {"error": error}, 400

        core = body.get("core", {})
        fields = CORE_SCHEMAS.get(model, {})
        core_schema = {"type": "object", "properties": fields,
                       "required": list(fields), "additionalProperties": False}
        error = validation_error(core_schema, core)
        if error:
            return {"error": error}, 400
        core = {key: value.strip() if isinstance(value, str) else value for key, value in core.items()}
        try:
            with connect() as db:
                row = stores[model].save(db, details, core, record_id)
        except psycopg.errors.UniqueViolation:
            return {"error": "That load reference already exists."}, 409
        except psycopg.errors.ForeignKeyViolation:
            return {"error": "Select an existing carrier."}, 400
        if not row:
            return {"error": "Record not found."}, 404
        return row, 200 if record_id is not None else 201

    @editor.delete("/api/models/Carrier/<int:record_id>")
    def delete_carrier(record_id):
        try:
            with connect() as db:
                deleted = db.execute(
                    "DELETE FROM charlestms.carriers WHERE id = %s RETURNING id",
                    (record_id,),
                ).fetchone()
        except psycopg.errors.ForeignKeyViolation:
            return {"error": "This carrier is assigned to a load and cannot be deleted."}, 409

        if deleted is None:
            return {"error": "Carrier not found."}, 404
        return "", 204

    @editor.delete("/api/models/Load/<int:record_id>")
    def delete_load(record_id):
        try:
            with connect() as db:
                deleted = db.execute(
                    "DELETE FROM charlestms.loads WHERE id = %s RETURNING id", (record_id,)
                ).fetchone()
        except psycopg.errors.ForeignKeyViolation:
            return {"error": "This load is referenced by another record."}, 409

        if deleted is None:
            return {"error": "Load not found."}, 404
        return "", 204

    @editor.delete("/api/models/shipment/<int:record_id>")
    def delete_shipment(record_id):
        try:
            with connect() as db:
                deleted = db.execute(
                    "DELETE FROM charlestms.shipment WHERE id = %s RETURNING id", (record_id,)
                ).fetchone()
        except psycopg.errors.ForeignKeyViolation:
            return {"error": "This shipment is referenced by another record."}, 409

        if deleted is None:
            return {"error": "Shipment not found."}, 404
        return "", 204

    return editor
