---
title: BigQuery
---

### Data Source Setup Screen

Enter the **Project ID** where Redash should run BigQuery jobs. Choose one authentication method per data source.

| Authentication | JSON Key File | Service Account Email to Impersonate |
| --- | --- | --- |
| Existing service account key | Upload the key | Leave blank |
| Application Default Credentials (ADC) | Leave empty | Leave blank |
| Service account impersonation via ADC | Leave empty | Enter the target service account email |

### Use a different service account per data source

Configure [ADC](https://cloud.google.com/docs/authentication/application-default-credentials) on the Redash workers, for example with Workload Identity Federation. Enable the IAM Service Account Credentials API and grant the worker identity `iam.serviceAccounts.getAccessToken` on each intended target service account. Limit this grant to the individual accounts. A shared worker can impersonate every account it is authorized to use.

Enter a target such as `reader@example.iam.gserviceaccount.com`. When migrating an existing connection, click **Remove saved file** before saving the target. Redash requests short-lived credentials for that account. If impersonation fails, the query fails.

Save the data source and click **Test Connection**. Run `SELECT SESSION_USER()` without cached results to check the effective identity. Removing a saved file does not revoke the key in Google Cloud. Check for other users of the key before disabling it.

### Query settings

- If your database schema exceeds 5000 tokens, untick the **Load Schema** box to stop Redash from loading it to the Query Editor screen. Many browsers will slow down or crash if the schema is too big.

- Since BigQuery 2.0, BigQuery supports its Legacy SQL syntax or [Standard SQL Syntax](https://cloud.google.com/bigquery/docs/reference/standard-sql/migrating-from-legacy-sql). Redash supports both, but Standard SQL is the default. This preference applies at the Data Source-level by toggling the **Use Standard SQL** box. Your selection here is passed to BigQuery along with your query text. If some of your queries use Legacy SQL and others use Standard SQL, you can create two data sources.

- You can read more about **Processing Location** [here](https://cloud.google.com/bigquery/docs/locations). If you receive a job not found error that looks like this: `Not found: Job <project_id>:<job_id>`, check that your Processing Location is correct.

- If you enter a **Scanned Data Limit**, Redash will perform a dry-run when you execute your query to check how much data will be processed. And if it is larger than the limit you specify, an error will appear.

- The **Maximum Billing Tier** is an integer number that Redash can pass along to BigQuery via their API. See [their documentation](https://cloud.google.com/bigquery/docs/reference/rest/v2/Job#jobconfigurationquery) for more info.

### BigQuery permissions

Grant the effective identity permission to run jobs in the project and read the relevant datasets. Typical predefined roles are BigQuery Job User on the job project and BigQuery Data Viewer on the datasets. See [BigQuery query permissions](https://cloud.google.com/bigquery/docs/running-queries#required_permissions) for details.

If you use a key file, follow Google's [service account key instructions](https://cloud.google.com/iam/docs/keys-create-delete) and upload the JSON file to the data source.
