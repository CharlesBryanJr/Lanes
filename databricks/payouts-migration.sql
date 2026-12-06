-- Replace APP_CLIENT_ID with the Databricks app service principal client ID.
BEGIN;
CREATE TABLE IF NOT EXISTS charlestms.payouts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    details jsonb NOT NULL CHECK (jsonb_typeof(details) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON charlestms.payouts TO "APP_CLIENT_ID";
GRANT USAGE ON SEQUENCE charlestms.payouts_id_seq TO "APP_CLIENT_ID";
COMMIT;
