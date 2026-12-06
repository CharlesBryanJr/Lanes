-- Replace APP_CLIENT_ID with the Databricks app service principal client ID.
BEGIN;
GRANT UPDATE (name, details) ON charlestms.carriers TO "APP_CLIENT_ID";
GRANT UPDATE (reference, origin, destination, carrier_id, details)
    ON charlestms.loads TO "APP_CLIENT_ID";
GRANT DELETE ON charlestms.loads TO "APP_CLIENT_ID";
GRANT DELETE ON charlestms.shipment TO "APP_CLIENT_ID";
GRANT SELECT, INSERT, UPDATE ON charlestms.model_records TO "APP_CLIENT_ID";
GRANT USAGE ON SEQUENCE charlestms.model_records_id_seq TO "APP_CLIENT_ID";
COMMIT;
