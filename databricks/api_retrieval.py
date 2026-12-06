"""Shared transport for server-configured external JSON feeds."""
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import jsonify
from psycopg import sql

from model_editor import RecordStore
from triumph_signing import configured_endpoint, sign_request

MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retrieve_triumph_records(path, query, normalize, feed, *, params=None):
    try:
        url = configured_endpoint(path)
    except ValueError as error:
        return {"error": str(error)}, 503
    if params:
        url += "?" + urlencode(params)

    api_request = Request(
        url,
        data=json.dumps(query).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        sign_request(api_request)
    except (ValueError, TypeError):
        return {"error": "Configure the Triumph access ID and a valid RSA private key."}, 503
    try:
        with build_opener(NoRedirects()).open(api_request, timeout=10) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            return {"error": f"The {feed} API response exceeded 4 MiB."}, 502
        result = jsonify(normalize(json.loads(body)))
        result.cache_control.no_store = True
        return result
    except HTTPError as error:
        if error.code in (401, 403):
            return {"error": f"Triumph rejected the signed request (HTTP {error.code}). Check the environment, credentials, and endpoint permissions."}, 502
        return {"error": f"Could not retrieve data from the configured {feed} API."}, 502
    except (URLError, OSError, HTTPException):
        return {"error": f"Could not retrieve data from the configured {feed} API."}, 502
    except (ValueError, TypeError, AttributeError, KeyError):
        return {"error": f"The {feed} API response did not match the expected format."}, 502


def save_retrieved_records(connect, table, identity, result, *, model=None, merge=None):
    counts = dict.fromkeys(("inserted", "updated", "unchanged"), 0)
    if not result["records"]:
        return {**result, "saved": counts}

    store = RecordStore(table, (), model)
    conditions = sql.SQL(" AND ").join(
        sql.SQL("details->>{} IS NOT DISTINCT FROM {}").format(sql.Placeholder(), sql.Placeholder())
        for _ in identity
    )
    if model:
        conditions += sql.SQL(" AND model = %s")
    lookup = sql.SQL("SELECT id, details FROM charlestms.{} WHERE {} ORDER BY id LIMIT 1 FOR UPDATE").format(
        sql.Identifier(table), conditions
    )
    with connect() as db:
        # Hold the lock until the batch commits so concurrent imports of the same feed cannot duplicate rows.
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"charlestms.import.{table}",))
        for incoming in result["records"]:
            params = tuple(part for key in identity for part in (key, incoming.get(key)))
            if model:
                params += (model,)
            current = db.execute(lookup, params).fetchone()
            if current is None:
                store.save(db, incoming, {}, None)
                counts["inserted"] += 1
                continue
            details = merge(current["details"], incoming) if merge else {**current["details"], **incoming}
            if details == current["details"]:
                counts["unchanged"] += 1
                continue
            store.save(db, details, {}, current["id"])
            counts["updated"] += 1
    return {**result, "saved": counts}
