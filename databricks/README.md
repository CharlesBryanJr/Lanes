# CharlesTMS on Databricks

The first lesson rebuilds two workflows from the original server. You can add a carrier, assign it to a load, and see that load in the browser. The new browser client and Flask API share a Databricks App. Lakebase Postgres stores the records. Use synthetic data for this learning project.

## Deploy the first workflow

1. In a Databricks workspace that has Apps and Lakebase Autoscaling, create an app named `charlestms-learning`. You can use the Flask Hello World template to create the app. Find the app's `DATABRICKS_CLIENT_ID` in its Environment tab.
2. Create a Lakebase project and open the SQL Editor on its main branch in the `databricks_postgres` database. Run `schema.sql`. Replace `APP_CLIENT_ID` in a copy of `lakebase-grants.sql` with the app's client ID, then run that SQL. This grants the app read and insert access to the learning schema. If the role already exists, skip the role creation statement.
3. In the Lakebase Connect dialog, copy the endpoint's hostname. From the branch's compute details, copy the endpoint resource name, which looks like `projects/<project>/branches/<branch>/endpoints/<endpoint>`. Fill in both placeholders in `app.yaml`. Databricks supplies the app's service principal identity. The code obtains a short-lived database token when opening a connection.
4. Install the Databricks CLI, open Terminal in this folder, and authenticate to your workspace. Replace the placeholders in the commands before running them.

   ```sh
   databricks auth login --host 'https://<workspace-host>'
   databricks sync . '/Workspace/Users/<your-email>/charlestms-learning'
   databricks apps deploy charlestms-learning --source-code-path '/Workspace/Users/<your-email>/charlestms-learning'
   ```

5. Open the URL shown on the app overview. Add a carrier named `Demo Freight`. Create `LOAD-001` from Chicago to Milwaukee and select that carrier. Refresh the page and confirm the load persists. Open `/health` on the same app URL to check that the app can read both tables.

[Official Databricks Apps and Lakebase deployment tutorial](https://docs.databricks.com/aws/en/oltp/projects/tutorial-databricks-apps-autoscaling)

## What to practice next

- In the Lakebase SQL Editor, join `charlestms.loads` to `charlestms.carriers`. Compare your result to the query in the API's `list_loads` function.
- Add a load status with a SQL migration. Display it in the browser and add an API route to update it. Update the app role's table grants for the new operation.
- Add invoices and drafts using the legacy workflows as the reference. Use test records while learning. Add TriumphPay sandbox integration only after confirming outbound access and setting up app secrets.
- After the transactional workflows work, use Databricks SQL with a Delta reporting dataset to explore loads by carrier and lane.

## Local verification

With a local Postgres instance running, create a database, set the standard `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and `PGPASSWORD` variables for that instance, and run `psql -f schema.sql`. Leave `ENDPOINT_NAME` unset for local Postgres.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
gunicorn --bind 127.0.0.1:8000 app:app
```

Open `http://127.0.0.1:8000`. Local mode uses your local Postgres credentials. In Databricks, app access is managed by Databricks Apps, and all users with app access share the demo records. The learning app has no separate user registration or per-user data access.

## Update the deployed app with the legacy models

1. In the Lakebase SQL Editor, on the same branch and database as the existing app, run `models-migration.sql`. It adds fields and a table without dropping the existing carriers or loads. Replace `APP_CLIENT_ID` in `models-grants.sql` with the client ID for the existing `charlestms` app and run that SQL. On a fresh setup, run the base schema and its grants first.
2. Copy the updated files into your Mac project folder. Keep the `app.yaml` you already configured with your Lakebase hostname and endpoint. Run the following from that folder, substituting your workspace folder and profile if needed.

   ```sh
   APP_PATH='/Workspace/Users/<your-email>/charlestms-learning'
   databricks sync . "$APP_PATH" --profile <your-profile>
   databricks apps deploy charlestms --source-code-path "$APP_PATH" --profile <your-profile>
   ```

3. In the app, click **Models**. Select a record or create one, use **Add an optional field** to insert a field with an example value, and edit the JSON before saving. **Field definitions** shows the types and nested shapes, including addresses, stops, shipments, measurements, line items, references, charges, and document requirements.

### Where to edit the app

- `app.py` contains the dispatch API. `model_editor.py` contains the model API, and `models.json` defines the legacy fields it validates.
- Use a new SQL migration when adding database columns or tables to an existing deployment.

Carrier names, load references, origins, destinations, and carrier assignments stay in the original tables. The old `Load.load_id` corresponds to **Load reference**. The additional fields use Postgres JSONB. Other top-level models have editable JSONB records. Cross-record legacy identifiers in those documents are preserved as values, with no implicit joins or payment actions. TriumphPay record types store payload drafts and do not call external services. Legacy profiles store profile fields without passwords or app accounts. Use synthetic records because users with access to the app share these records.

For local Postgres after upgrading, run `psql -f models-migration.sql` as well as the base schema. The tailored grants are only needed when running as a separate app role.

## Retrieve paperwork submissions

Open `/paperwork-submissions` and choose **Load sample response** to try the mapper.
**Retrieve and save to Lakebase** makes a signed POST to
`/paperwork_submissions/list` using the Triumph configuration below.
The page saves validated records to `charlestms.paperwork_submissions`.
To insert the sample records, choose **Save sample to Lakebase** after previewing them.

## Retrieve transmissions

Open `/transmissions` and choose **Load sample response** to preview the mapping.
Live retrieval makes a signed POST to `/transmissions/list`. Pagination sends
the one-based `current_page` query parameter.
Live retrieval validates and saves each fetched page to `charlestms.transmission`
with document metadata intact. Document URLs are stored as metadata.
To insert the sample record, choose **Save sample to Lakebase** after previewing it.

## Query payouts and invoice drafts

Open `/payouts` or `/invoice-drafts`. Enter the date range with timezone offsets
and an optional division. **Query and save to Lakebase** sends the JSON filters
to the configured reporting endpoint and saves the returned records. The forms
send null for page and page size at both levels, using the provider's defaults.

Triumph signs each report POST with TPAY-AUTH-V2. The app uses the exact JSON
bytes sent to Triumph, the request path, a UTC timestamp, and a fresh request ID
to generate the RSA signature server-side.

1. Set `TRIUMPH_BASE_URL` to your Triumph HTTPS origin. The sandbox origin is
   `https://sandbox.api.triumph.io`. Queries use `/payouts/list` and `/drafts/list`.
2. In a dedicated Databricks secret scope, save the issued sandbox access ID as
   `access-id` and the complete multiline RSA PEM as `private-key-pem`. In
   `charlestms` **Settings → Resources → Add resource → Secret**, add both
   secrets with **Can read** and resource keys `access-id` and
   `private-key-pem`, respectively.
3. Deploy with the existing credential references in `app.yaml`.

   ```yaml
   - name: TRIUMPH_ACCESS_ID
     valueFrom: access-id
   - name: TRIUMPH_PRIVATE_KEY_PEM
     valueFrom: private-key-pem
   ```

Run `payouts-migration.sql` as the Lakebase database owner before saving payout
records. Invoice drafts use the existing `Draft_tp` model in
`charlestms.model_records`. **Load sample response** previews the fixture.
**Save sample to Lakebase** writes it explicitly.

## Submit a carrier invoice to Triumph sandbox

1. Open `/carrier-invoices`, or use **Invoice** on a carrier with a TMS ID.
2. Enter the invoice JSON or load the sample. Review it and choose
   **Send to sandbox**. The app saves the invoice and records its request ID in
   Lakebase before posting the signed request to `/carrier_invoice/upsert`.
3. Use **Check status** to query Triumph's disposition for that request ID.
   Acceptance indicates the request is queued for processing. If a response
   times out, check the disposition before submitting again.

This workflow targets `https://sandbox.api.triumph.io` and uses the app's
`TRIUMPH_ACCESS_ID` and `TRIUMPH_PRIVATE_KEY_PEM` signing configuration.


### Triumph endpoint reference

| Path | App use |
| --- | --- |
| `/auth_test` | Verify credentials in Triumph's Postman collection |
| `/request_dispositions/list` | Check sandbox carrier invoice request status |
| `/carrier/upsert` | Carrier export endpoint |
| `/customer/upsert` | Customer export endpoint |
| `/load/upsert` | Load export endpoint |
| `/shipment/upsert` | Shipment export endpoint |
| `/carrier_invoice/upsert` | Submit carrier invoices to sandbox |
| `/credit_note/upsert` | Credit note export endpoint |
| `/paperwork_submissions/list` | Retrieve paperwork submissions |
| `/transmissions/list` | Retrieve transmissions |
| `/payouts/list` | Query payouts |
| `/drafts/list` | Query invoice drafts |

### Triumph diagnostic pages

1. Apply `triumph-diagnostics-migration.sql` to provision the Lakebase history
   tables for authentication tests and disposition lookups.
2. Open `/triumph-auth` to test the configured signing credentials. Lakebase
   records the test outcome, HTTP status, and request ID.
3. Open `/request-dispositions` and choose saved request IDs or enter up to 100
   IDs, one per line. Each lookup stores the corresponding status and any
   returned details. Triumph only reports dispositions when available.
