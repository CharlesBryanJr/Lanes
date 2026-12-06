-- Run as the database owner. Existing carriers and loads are preserved.
BEGIN;

ALTER TABLE charlestms.carriers
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(details) = 'object');
ALTER TABLE charlestms.loads
    ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(details) = 'object');

CREATE TABLE IF NOT EXISTS charlestms.model_records (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model text NOT NULL CHECK (model IN (
        'Invoice', 'InvoiceDraftTo', 'CreditNotes', 'Carrier_tp', 'Load_tp',
        'Invoice_tp', 'Draft_tp', 'user', 'postMessage'
    )),
    details jsonb NOT NULL CHECK (jsonb_typeof(details) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS model_records_by_type
    ON charlestms.model_records (model, id DESC);

COMMIT;
