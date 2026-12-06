import json
import os
from functools import lru_cache
from pathlib import Path

import psycopg
import paperwork_api
import transmission_api
from api_retrieval import save_retrieved_records
from carrier_invoice_api import create_carrier_invoices
from databricks.sdk import WorkspaceClient
from flask import Flask, jsonify, render_template, request
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.rows import dict_row
from model_editor import create_editor
from payment_queries import create_payment_queries
from paperwork_api import paperwork
from transmission_api import transmissions
from triumph_diagnostics import create_triumph_diagnostics

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 262_144


@lru_cache(maxsize=1)
def workspace_client():
    return WorkspaceClient()


def connect():
    options = {"connect_timeout": 10, "row_factory": dict_row}
    endpoint = os.getenv("ENDPOINT_NAME")
    if endpoint:
        options["user"] = os.getenv("PGUSER") or os.environ["DATABRICKS_CLIENT_ID"]
        options["password"] = workspace_client().postgres.generate_database_credential(
            endpoint=endpoint
        ).token

    # libpq reads PGHOST, PGDATABASE, PGPORT and PGSSLMODE from the environment.
    return psycopg.connect(**options)


@app.get("/")
def index():
    return render_template("dashboard.html")


@app.get("/health")
def health():
    with connect() as db:
        db.execute("SELECT 1 FROM charlestms.carriers LIMIT 1")
        db.execute("SELECT 1 FROM charlestms.loads LIMIT 1")
    return {"status": "ok"}


@app.errorhandler(psycopg.Error)
def database_error(error):
    app.logger.error("Database request failed (%s)", type(error).__name__)
    return {"error": "Database unavailable. Check the app logs and database grants."}, 503


def read_fields(*fields):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object.")
    for field in fields:
        value = body.get(field)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100:
            raise ValueError(f"{field} must be 1 to 100 characters.")
        body[field] = value.strip()
    return body


@app.get("/api/carriers")
def list_carriers():
    with connect() as db:
        return jsonify(db.execute(
            "SELECT id, name FROM charlestms.carriers ORDER BY name, id"
        ).fetchall())

@app.get("/carriers")
def carriers_page():
    return render_template("carriers.html")

@app.post("/api/carriers")
def create_carrier():
    try:
        body = read_fields("name")
    except ValueError as error:
        return {"error": str(error)}, 400
    with connect() as db:
        carrier = db.execute(
            "INSERT INTO charlestms.carriers (name) VALUES (%s) RETURNING id, name",
            (body["name"],),
        ).fetchone()
    return carrier, 201

@app.get("/api/carriers/search")
def search_carriers():
    query = request.args.get("q", "").strip()
    before = request.args.get("before", type=int)

    if len(query) > 100:
        return {"error": "Search must be 100 characters or fewer."}, 400
    if before is not None and not 1 <= before <= 2**63 - 1:
        return {"error": "Invalid page cursor."}, 400

    with connect() as db:
        rows = db.execute(
            """
            SELECT id, name, details
            FROM charlestms.carriers
            WHERE (
                strpos(lower(name), lower(%(query)s)) > 0
                OR strpos(lower(COALESCE(details->>'tms_id', '')), lower(%(query)s)) > 0
                OR id::text = %(query)s
            )
            AND (%(before)s::bigint IS NULL OR id < %(before)s::bigint)
            ORDER BY id DESC
            LIMIT 51
            """,
            {"query": query, "before": before},
        ).fetchall()

    return {
        "records": rows[:50],
        "next": rows[49]["id"] if len(rows) > 50 else None,
    }


@app.get("/loads")
def loads_page():
    preset = Path(app.root_path) / "templates" / "load_preset.json"
    return render_template("loads.html", load_preset=json.loads(preset.read_text(encoding="utf-8")))


@app.get("/shipments")
def shipments_page():
    preset = Path(app.root_path) / "templates" / "shipment_preset.json"
    return render_template("shipments.html", shipment_preset=json.loads(preset.read_text(encoding="utf-8")))


@app.get("/paperwork-submissions")
def paperwork_submissions_page():
    return render_template("paperwork_submissions.html")


@app.get("/transmissions")
def transmissions_page():
    return render_template("transmissions.html")


@app.post("/api/paperwork-submissions/retrieve")
@app.post("/api/transmissions/retrieve")
def retrieve_and_save():
    if not request.is_json:
        return {"error": "Send the request as JSON."}, 415
    if request.path.startswith("/api/paperwork-submissions/"):
        return paperwork_api.retrieve_submissions(connect)
    return transmission_api.retrieve_transmissions(connect)


@app.post("/api/paperwork-submissions/sample")
@app.post("/api/transmissions/sample")
def save_sample():
    if not request.is_json:
        return {"error": "Send the request as JSON."}, 415
    if request.path.startswith("/api/paperwork-submissions/"):
        return save_retrieved_records(connect, paperwork_api.TABLE, paperwork_api.IDENTITY,
                                      paperwork_api.sample_submissions())
    return save_retrieved_records(connect, transmission_api.TABLE, transmission_api.IDENTITY,
                                  transmission_api.sample_transmissions())


@app.get("/api/shipments/search")
def search_shipments():
    query = request.args.get("q", "").strip()
    before = request.args.get("before", type=int)
    if len(query) > 100:
        return {"error": "Search must be 100 characters or fewer."}, 400
    if before is not None and not 1 <= before <= 2**63 - 1:
        return {"error": "Invalid page cursor."}, 400

    with connect() as db:
        rows = db.execute(
            """
            SELECT id, details
            FROM charlestms.shipment
            WHERE (
                strpos(lower(COALESCE(details->>'shipment_id', '')), lower(%(query)s)) > 0
                OR strpos(lower(COALESCE(details->>'tms_id', '')), lower(%(query)s)) > 0
                OR strpos(lower(COALESCE(details->>'shipment_tms_id', '')), lower(%(query)s)) > 0
                OR id::text = %(query)s
            )
            AND (%(before)s::bigint IS NULL OR id < %(before)s::bigint)
            ORDER BY id DESC
            LIMIT 51
            """,
            {"query": query, "before": before},
        ).fetchall()
    return {"records": rows[:50], "next": rows[49]["id"] if len(rows) > 50 else None}


@app.get("/api/loads/carriers")
def load_carrier_choices():
    with connect() as db:
        rows = db.execute(
            "SELECT id, name, details->>'tms_id' AS tms_id FROM charlestms.carriers ORDER BY name, id"
        ).fetchall()
    return jsonify(rows)


@app.get("/api/loads/search")
def search_loads():
    query = request.args.get("q", "").strip()
    before = request.args.get("before", type=int)
    if len(query) > 100:
        return {"error": "Search must be 100 characters or fewer."}, 400
    if before is not None and not 1 <= before <= 2**63 - 1:
        return {"error": "Invalid page cursor."}, 400

    with connect() as db:
        rows = db.execute(
            """
            SELECT l.id, l.reference, l.origin, l.destination, l.carrier_id, l.details, c.name AS carrier
            FROM charlestms.loads AS l
            JOIN charlestms.carriers AS c ON c.id = l.carrier_id
            WHERE (
                strpos(lower(l.reference), lower(%(query)s)) > 0
                OR strpos(lower(c.name), lower(%(query)s)) > 0
                OR strpos(lower(COALESCE(l.details->>'tms_id', '')), lower(%(query)s)) > 0
                OR l.id::text = %(query)s
            )
            AND (%(before)s::bigint IS NULL OR l.id < %(before)s::bigint)
            ORDER BY l.id DESC
            LIMIT 51
            """,
            {"query": query, "before": before},
        ).fetchall()
    return {"records": rows[:50], "next": rows[49]["id"] if len(rows) > 50 else None}


@app.get("/api/loads")
def list_loads():
    with connect() as db:
        return jsonify(db.execute("""
            SELECT l.id, l.reference, l.origin, l.destination, c.name AS carrier
            FROM charlestms.loads AS l
            JOIN charlestms.carriers AS c ON c.id = l.carrier_id
            ORDER BY l.id DESC
        """).fetchall())


@app.post("/api/loads")
def create_load():
    try:
        body = read_fields("reference", "origin", "destination")
    except ValueError as error:
        return {"error": str(error)}, 400
    carrier = body.get("carrier_id")
    if type(carrier) is not int or not 1 <= carrier <= 2**53 - 1:
        return {"error": "Select a carrier."}, 400

    try:
        with connect() as db:
            load = db.execute("""
                INSERT INTO charlestms.loads (reference, origin, destination, carrier_id)
                VALUES (%s, %s, %s, %s) RETURNING id, reference, origin, destination, carrier_id
            """, (body["reference"], body["origin"], body["destination"], carrier)).fetchone()
    except UniqueViolation:
        return {"error": "That load reference already exists."}, 409
    except ForeignKeyViolation:
        return {"error": "Selected carrier does not exist."}, 400
    return load, 201

app.register_blueprint(create_editor(connect))
app.register_blueprint(paperwork)
app.register_blueprint(transmissions)
app.register_blueprint(create_payment_queries(lambda: connect()))
app.register_blueprint(create_carrier_invoices(lambda: connect()))
app.register_blueprint(create_triumph_diagnostics(lambda: connect()))
