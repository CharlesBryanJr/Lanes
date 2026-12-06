-- Replace APP_CLIENT_ID with the Databricks app service principal client ID.
BEGIN;

CREATE TABLE IF NOT EXISTS charlestms.triumph_auth_tests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    checked_at timestamptz NOT NULL DEFAULT now(),
    request_id uuid NOT NULL,
    endpoint text NOT NULL,
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    outcome text NOT NULL CHECK (outcome IN ('passed', 'rejected', 'unavailable'))
);

CREATE TABLE IF NOT EXISTS charlestms.triumph_request_dispositions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    checked_at timestamptz NOT NULL DEFAULT now(),
    lookup_request_id uuid NOT NULL,
    request_id text NOT NULL,
    endpoint text NOT NULL,
    status text NOT NULL,
    details jsonb CHECK (details IS NULL OR jsonb_typeof(details) = 'object')
);

GRANT SELECT, INSERT ON charlestms.triumph_auth_tests,
    charlestms.triumph_request_dispositions
TO "APP_CLIENT_ID";

COMMIT;
