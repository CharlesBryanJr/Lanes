-- Run after models-migration.sql. Existing IDs and JSON details are preserved.
BEGIN;

-- PostgreSQL assigned this name to the original inline CHECK on model.
ALTER TABLE charlestms.model_records
    DROP CONSTRAINT IF EXISTS model_records_model_check;

UPDATE charlestms.model_records AS records
SET model = names.new_name
FROM (VALUES
    ('Carrier_tp', 'carrier'),
    ('Load_tp', 'load'),
    ('Invoice', 'carrier_invoice'),
    ('CreditNotes', 'credit_note'),
    ('InvoiceDraftTo', 'drafts')
) AS names(old_name, new_name)
WHERE records.model = names.old_name;

ALTER TABLE charlestms.model_records
    ADD CONSTRAINT model_records_model_check CHECK (model IN (
        'carrier', 'load', 'carrier_invoice', 'credit_note', 'drafts',
        'customer', 'shipment', 'paperwork_submissions', 'customer_invoice',
        'Invoice_tp', 'Draft_tp', 'user', 'postMessage'
    ));

COMMIT;
