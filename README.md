# Mo - Proactive Prevention Care Agent

A patient account application for PDF extraction and preventive-health decision support. Python/FastAPI serves the interface, isolated account workspaces and the team's prevention rules, with SQLite and private PDFs under one persistent data directory.

Team repository: [Aws-Alan-Qovery-Hackathon---Doctineers](https://github.com/abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers).

Live app: [Open Mo](https://z85bc093c-z71d7918a-gtw.z3bfa4a28.rustrocks.me). Create an account, then upload your documents.

## Ready in this foundation

- Patient and doctor signup/login with passwords of 4?128 characters, expiring HttpOnly sessions, CSRF protection and isolated account document stores.
- Dashboard, Documents and Profile tabs: editable demographics, sourced profile suggestions and original PDF previews.
- A dashboard using all the patient's documents, with severity/status labels, linked PDF evidence and expandable criteria, quotes and guideline citations.
- All platform doctors receive pending clinical reviews in a shared inbox. The first doctor to resolve an item keeps it in their own review history; it disappears for other doctors. Decisions and comments appear on the patient dashboard. Changes to supporting data require a fresh review.
- Doctors receive identity-redacted evidence PDFs and anonymous case labels, with all contributing reports available together. Patient originals are preserved.
- A doctor can request information and follow the case; the patient replies with a comment or shares an existing library PDF directly with that doctor.
- PDF intake, authenticated original-file retrieval, individual deletion and a confirmed Delete all documents action in Documents and Profile. Bulk deletion removes PDFs and derived data while preserving your account and manually entered profile.
- Local PDF extraction with complete page text, layout, tables, narrative sections and evidence-linked measurements, plus validated external extraction submissions.
- Recursive, repeatable batch ingestion and full JSON/text exports with a dated patient timeline.
- Guideline-matching submissions with evidence and mandatory pending review for critical recommendations.
- The integrated teammate DXA and FIB-4 rules, with missing-information questions and physician-review boundaries. Confidence is not invented when the engine supplies no score.
- The existing Claude API integration through the hackathon gateway or directly through Amazon Bedrock, retained for worker/API use.
- Docker, persistent local storage, health endpoints and AWS/Qovery deployment instructions.

Broader guideline coverage and professional identity verification remain integration work. Doctor roles are self-selected for this hackathon prototype. Doctors can access pending review evidence and their own completed reviews. The workspace extracts each uploaded PDF automatically, with progress, review notes and retry controls. The parser reads uploaded bytes; it never reads the sample manifest or saved handoff answers. Scanned pages are flagged for OCR or review; OCR is not implemented. The prevention engine supplies guideline citation text; a guideline PDF link appears only when an actual source is supplied.

## Run locally

Use Python 3.12 from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:APP_ENV='development'
$env:DATA_DIR='./data'
.\.venv\Scripts\python.exe scripts/run_local.py
```

Open `http://127.0.0.1:8000`, create an account and sign in. Upload your PDFs in Documents; Dashboard shows combined recommendations, and Profile lets you edit Name, Age, Sex and optional birth date or accept sourced report values. Entered demographics are never silently overwritten by a conflicting report. The UI does not require a workspace API token.

Each account starts with an empty document library. Existing legacy demo documents remain preserved in the original workspace; they are not assigned to the first person signing up. Upload the synthetic PDFs from `demo/pdfs/` into your account to test the full experience. Account databases and sessions remain local and ignored by Git.

`APP_API_TOKEN` still protects the legacy worker workspace, and production requires it. It is distinct from patient passwords and the model gateway key. Production account cookies require HTTPS; the reverse proxy must preserve the external Host header. See the [patient API contract](docs/patient-workspace-contract.md).

The local launcher loads supported settings from the ignored `.env` without overriding existing process environment variables. If `.env` does not exist, copy `.env.example` and fill `GATEWAY_API_KEY` with the application key supplied for this team. Preserve any existing `.env`. Direct `uvicorn` launches do not automatically load that file; Docker Compose does.

## Clinical review

Create a doctor account with the Doctor role. Flagged recommendations automatically enter every doctor's shared inbox; patients do not choose a doctor. The first doctor to submit a decision and comment resolves that version. It leaves all pending inboxes and remains in the resolver's read-only review history. Patients see the doctor's name, comment and decision. Routine removes clinical-review priority; wrongly flagged items remain visible as dismissed. Changed supporting data creates a new pending review. Deleting documents or clearing extractions removes associated stored review history. See the [doctor review contract](docs/doctor-review-contract.md).

Release `6f0a1f1` is serving at the public URL with initial case PDFs for answer-based reviews, the restored compact layout, anonymized documents, doctor follow-up and Alan logo. Readiness, protected follow-up routes and exact frontend/Alan-logo content were verified. Qovery deployments remain manual.

## Anonymized evidence and follow-up

Doctor-facing cases hide patient names, usernames, dates of birth and social-security identifiers in the JSON, filenames and generated PDF copies. Age, sex, weight and clinical content are retained. Every document contributing to the recommendation is listed; doctors can open individual anonymized PDFs or download the full evidence bundle. The patient still sees their unchanged original PDFs.

A doctor can request documents or a comment before making a decision. That request reserves the open case for that doctor. Patients see requests on their dashboard and can reply with a comment, choose an existing library document, or use Share with doctor from a selected document. Responses and anonymized attachments return only to the doctor following the case. Source changes keep an open follow-up with its owner; final resolution closes its requests and retains the resolver's history.

Automated identity removal supports selectable-text PDFs and recognized identity fields. Unsupported image/scanned documents are blocked from doctor delivery rather than falling back to an original. This is identity redaction with defined detection limits, not a guarantee of complete anonymization of arbitrary clinical narratives. See the [anonymized follow-up contract](docs/anonymized-followup-contract.md).

## Connect the team components

The [integration contract](docs/integration-contract.md) is the shared interface for extraction and guideline workers. The live API also publishes `/openapi.json`.

1. Upload a PDF with `POST /api/v1/documents`, multipart field `file`.
2. Retrieve its bytes with `GET /api/v1/documents/{id}/file`.
3. Run local extraction with `POST /api/v1/documents/{id}/extract`, or submit an external worker's pages and observations to `PUT /api/v1/documents/{id}/extraction`. Retrieve full local-parser output with `GET /api/v1/documents/{id}/artifact`.
4. Submit guideline recommendations to `PUT /api/v1/documents/{id}/matching`, following the current extraction version requirements in the contract.
5. Refresh the agent workspace to see stored results. Critical recommendations remain pending clinical review.

The above legacy worker endpoints use the configured bearer token and operate on the retained shared workspace. Patient routes under `/api/v1/patient` instead require an account session and enforce isolation; authenticated mutations also require `X-CSRF-Token`. The UI uses these patient routes. Clinician approval permissions are not implemented.

## Sample validation and teammate data

The [committed synthetic demo](demo/README.md) contains all 20 PDFs, saved JSON/text exports and a [downloadable handoff archive](demo/teammate-handoff.zip) for the teammate building guideline matching. Tests upload renamed PDFs into temporary empty stores and verify newly generated results; they do not modify the active workspace or depend on preloaded answers. Existing local documents and exports are retained too. See the [teammate handoff](docs/teammate-extraction-handoff.md).

Optional batch ingestion is also available. Run this from the repository root to register and extract the shared synthetic PDFs without modifying the reference files:

```powershell
.\.venv\Scripts\python.exe scripts/ingest_documents.py --input demo/pdfs --output output/extraction --data-dir data
```

Identical PDFs reuse their existing document IDs on subsequent runs. `output/extraction/corpus.json` contains full per-document artifacts, `profile.json` groups reports by evidenced patient identity and date of birth, and `documents/` contains individual JSON and text exports. Historical measurements and report/collection dates remain separate. Runtime uploads and generated exports remain ignored; only the explicitly shared synthetic reference copies under `demo/` are versioned. Demo data is excluded from the Docker image.

The [extraction contract](docs/extraction-contract.md) describes the reusable fields and provenance. Full source text is preserved even when a narrative fact is not normalized into a structured field; structured measurements cover recognized table layouts. The parser performs no guideline matching or clinical calculations.

## Enable Claude through the hackathon gateway

The example configuration selects `LLM_PROVIDER=gateway` with `GATEWAY_BASE_URL=https://ze800a795-zaa24ca99-gtw.qovery.dev` and `GATEWAY_MODEL_ID=claude-sonnet`. Put only the team's application key in `GATEWAY_API_KEY`, in the ignored local `.env` or a Qovery service secret. Keep the separate coding key for coding tools; the app does not read `ANTHROPIC_AUTH_TOKEN` or the coding-tool setup variables.

This provider calls the Anthropic Messages-compatible `/v1/messages` route with a bearer token. A live end-to-end request through the local application's chat endpoint returned HTTP 200 and the expected response using `claude-sonnet` and the application key. The supplied setup also lists `claude-opus` and `claude-haiku`; those aliases have not been tested.

Gateway mode does not require AWS credentials, an AWS region or boto3 at application runtime. The server sends the selected saved extraction and current question to the gateway. Chat provides single-turn document assistance and does not retain conversation history on the server or run clinical eligibility rules. Missing configuration or provider failure produces an explicit unavailable response. There is no automatic fallback to another provider or billing path.

## Optional direct Bedrock connection

Set `LLM_PROVIDER=bedrock`, `AWS_REGION` and `BEDROCK_MODEL_ID` to the team's accessible Claude model or inference profile, and provide credentials through the normal AWS SDK credential chain. On AWS, use the application workload's IAM role where available. Direct Bedrock requires boto3. Keep keys out of browser code and source control. If `LLM_PROVIDER` is unset, the application retains the original `bedrock` default; `.env.example` explicitly selects `gateway`.

The adapter uses [Amazon Bedrock Converse](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) and accepts a model or inference-profile ID. It sends only the selected saved extraction and the current question, with a bounded context size. Chat is single-turn document assistance; it does not run the clinical decision engine or retain conversation history on the server. Missing configuration or failed AWS access produces an explicit unavailable response.

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --check web/app.js
```

The tests use temporary document storage, generated PDF fixtures and mocked model-provider transports. Corpus checks also validate the supplied demo PDFs when present, without using their manifest as an extraction source. Tests do not establish general clinical extraction accuracy or live gateway/AWS access. Container verification requires Docker; see the [deployment guide](docs/deployment.md) for build/run commands, Qovery settings and required target configuration.

The optional browser suite exercises the document workspace on desktop and mobile with intercepted synthetic API responses. Start the local application in another terminal, then run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
$env:MO_RUN_UI_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_ui.py -v
```

The suite uses installed Microsoft Edge on Windows when available. Set `MO_UI_BROWSER_EXECUTABLE` to another Chromium browser executable, or install Playwright Chromium using `.\.venv\Scripts\python.exe -m playwright install chromium`. Use `MO_UI_BASE_URL` to target a different local server. Without the explicit opt-in, ordinary test discovery skips browser tests. Screenshots are saved under the ignored `output/ui-qa/` directory; no test calls reach the real document store or model gateway.

## Storage and deployment

Run one process and one replica with persistent `DATA_DIR`. Replacing extraction invalidates existing guideline results. Deleting a document removes its original PDF and saved results. **Clear extracted data** clears every document's saved extraction, full artifact and matching results after confirmation while retaining uploaded PDFs for another run. Offline handoffs remain unchanged. Runtime uploads, secrets and generated data stay ignored; the deliberately shared synthetic `demo/` reference is versioned but excluded from Docker.

The deployment target is the provided [Qovery organization](https://console.qovery.com/organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/overview) on AWS. Authenticated discovery confirmed team-Doctineers / Firstbuild / Hackathon Cluster 1 in eu-west-3. The existing mo-api service uses the root Dockerfile and persistent storage. Live gateway inference has passed both locally and from the deployed service. Direct AWS model credentials are only needed if selecting Bedrock instead of the supplied gateway. The [hackathon checklist](docs/hackathon-checklist.md) tracks deployment, Claude and PR-preview evidence; Thryve is excluded.

The [worklog](worklog.md) tracks current ownership, decisions, checks and unfinished work.

Answer-based clinical reviews include the initial same-patient reports as clearly labeled case context, available before a doctor requests additional information. These context reports are not presented as proof of the patient answers.
