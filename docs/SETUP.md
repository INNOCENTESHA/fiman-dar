# FIMAN setup guide (all in the browser)

Everything below is done in web consoles. Nothing is installed or stored on your PC.
Do the steps in order; each one unlocks a part of the system.

| Step | Unlocks | Cost | Time |
|---|---|---|---|
| 1. Alert approval | Safe alerts (nothing sent without approval) | Free | 2 min |
| 2. Google Earth Engine + storage (optional) | Basin outline and people-exposed figures. Basic flood maps already work without it | Free for non-commercial use | 15 min |
| 3. Africa's Talking | SMS and USSD | Pay per SMS (sandbox free) | 10 min |
| 4. Supabase | Sensors, resident sign-up, community reports | Free tier | 10 min |

Where a step says **add a secret** or **add a variable**, go to the repo on GitHub →
**Settings** → **Secrets and variables** → **Actions**, then the **Secrets** or **Variables**
tab → **New repository secret / variable**.

---

## 1. Alert approval (do this first)

1. Repo → **Settings** → **Environments** → **New environment**, name it `alerts`.
2. Tick **Required reviewers**, add yourself (and the duty officer), **Save protection rules**.

From now on, when an alert is prepared, GitHub emails the reviewers and waits. Nothing is sent
until one of you clicks **Approve and deploy** on the workflow run.

## 2. Google Earth Engine and Cloud Storage (optional)

The public map already shows Sentinel-1 flood maps from open data on Microsoft Planetary
Computer, with no account. Earth Engine adds the traced Msimbazi basin outline, the HAND
terrain mask and the number of people exposed (WorldPop).


1. Open <https://console.cloud.google.com/projectcreate>, create a project, e.g. `fiman-dar`.
   Note the **Project ID**.
2. Register it for Earth Engine: <https://code.earthengine.google.com/register> →
   *Use with a Cloud project* → *Unpaid usage* → *Academia & Research* or *Nonprofit* →
   choose your project.
3. Enable the API: <https://console.cloud.google.com/apis/library/earthengine.googleapis.com> → **Enable**.
4. Create a bucket: <https://console.cloud.google.com/storage/create-bucket>, name e.g.
   `fiman-dar-data`, location **africa-south1**. Untick *Enforce public access prevention*.
   - Bucket → **Permissions** → **Grant access** → principal `allUsers`,
     role **Storage Object Viewer** (the flood maps are open data).
5. Create a service account: <https://console.cloud.google.com/iam-admin/serviceaccounts/create>,
   name `fiman-runner`, roles **Earth Engine Resource Writer**, **Service Usage Consumer** and
   **Storage Object Admin**.
6. Service account → **Keys** → **Add key** → **JSON**. The browser downloads the key file.
   Open it, copy all of its text, paste it into a new GitHub secret `EE_SERVICE_ACCOUNT_KEY`,
   then **delete the downloaded file** from your Downloads folder.
7. Add variables `GOOGLE_CLOUD_PROJECT` = your project ID and `FIMAN_GCS_BUCKET` = bucket name.
8. In the repo, edit `web/config.js` on GitHub (pencil icon) and set
   `dataBaseUrl: "https://storage.googleapis.com/fiman-dar-data"`.
9. Bucket CORS (so the public map can read the files): open **Cloud Shell** (the `>_` icon at the
   top of the console; it runs in the cloud) and paste:
   ```
   echo '[{"origin":["*"],"method":["GET"],"maxAgeSeconds":3600}]' > cors.json
   gcloud storage buckets update gs://fiman-dar-data --cors-file=cors.json
   ```
10. Test: **Actions** → **Flood mapping (Sentinel-1)** → **Run workflow** with
    `2024-04-18` and `2024-05-01` (April 2024 floods). The run summary shows flooded area and
    people exposed; the map shows the flood layer.

## 3. Africa's Talking (SMS and USSD)

1. Sign up at <https://account.africastalking.com/auth/register>.
2. Start in the **Sandbox**: Settings → API Key → generate. Add secrets `AT_USERNAME` = `sandbox`,
   `AT_API_KEY` = the key, `AT_RECIPIENTS` = your test numbers (e.g. `+2557XXXXXXXX`,
   comma-separated). Use the sandbox simulator to see messages.
3. For real SMS: create a live app, top up, apply for a **Sender ID** (e.g. `FIMAN`), then change
   the secrets to the live username/key and add `AT_SENDER_ID`.
4. USSD: after step 4 below, in the dashboard → **USSD** → **Create channel**, and set the callback
   to `https://<project-ref>.supabase.co/functions/v1/ussd?key=<USSD_CALLBACK_KEY>`.

## 4. Supabase (database, sensors, USSD sign-up)

1. Create a project at <https://supabase.com/dashboard/new> (region closest to Tanzania).
2. **SQL Editor** → run, in order, the files in `supabase/migrations/` (copy each file's text
   from GitHub and click **Run**).
3. **Edge Functions** → **Deploy a new function** → **Via editor**:
   - name `ussd`, paste `supabase/functions/ussd/menu.ts` as `menu.ts` and `index.ts` as `index.ts`;
   - name `ingest-reading`, paste `supabase/functions/ingest-reading/index.ts`.
   - For both, turn off **Verify JWT** (they use their own keys).
4. **Edge Functions** → **Secrets** → add `USSD_CALLBACK_KEY` = a long random value (e.g. from
   <https://www.random.org/strings/>, 32 characters).
5. **Project Settings** → **API**: add GitHub variable `SUPABASE_URL` = the Project URL and secret
   `SUPABASE_SERVICE_KEY` = the `service_role` key. Never put this key in the website.

## 5. Going live

Keep `CAP_STATUS` unset (alerts are marked **ZOEZI/EXERCISE** and only go to `AT_RECIPIENTS`)
until thresholds in `config/alerts/thresholds.yaml` are agreed with TMA and the Wami/Ruvu Basin
Water Board. Then add the variable `CAP_STATUS` = `Actual`; signed-up residents will start
receiving approved alerts.
