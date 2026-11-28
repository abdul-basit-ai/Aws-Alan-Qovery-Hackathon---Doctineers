# Mo preventive intelligence

A hackathon foundation for document intake, a medical-document agent workspace and integration with the team's PDF extraction and guideline-matching services. The application is Python/FastAPI with a static UI, SQLite metadata and private PDF files in one persistent data directory.

Team repository: [Aws-Alan-Qovery-Hackathon---Doctineers](https://github.com/abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers).

## Ready in this foundation

- PDF intake, authenticated original-file retrieval and document deletion.
- Validated extraction submissions with page-level evidence and source quotes.
- Guideline-matching submissions with evidence and mandatory pending review for critical recommendations.
- An agent workspace that displays actual API state and calls Claude through the hackathon gateway or directly through Amazon Bedrock.
- Docker, persistent local storage, health endpoints and AWS/Qovery deployment instructions.

PDF extraction, clinical eligibility rules, guideline retrieval and clinician approval are integration work. An uploaded document remains awaiting extraction until a worker submits a result. Model configuration alone does not establish working provider access.

## Run locally

Use Python 3.12 from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:APP_ENV='development'
$env:DATA_DIR='./data'
.\.venv\Scripts\python.exe scripts/run_local.py
```

Open `http://127.0.0.1:8000`. Development mode permits a blank API token for local use. Set `APP_API_TOKEN` in the server environment to require authentication, then enter the same token in the UI. Production refuses to start without a token. The UI keeps the token in page memory only.

The local launcher loads supported settings from the ignored `.env` without overriding existing process environment variables. If `.env` does not exist, copy `.env.example` and fill `GATEWAY_API_KEY` with the application key supplied for this team. Preserve any existing `.env`. Direct `uvicorn` launches do not automatically load that file; Docker Compose does.

## Connect the team components

The [integration contract](docs/integration-contract.md) is the shared interface for extraction and guideline workers. The live API also publishes `/openapi.json`.

1. Upload a PDF with `POST /api/v1/documents`, multipart field `file`.
2. Retrieve its bytes with `GET /api/v1/documents/{id}/file`.
3. Submit the extracted pages and observations to `PUT /api/v1/documents/{id}/extraction`.
4. Submit guideline recommendations to `PUT /api/v1/documents/{id}/matching`, following the current extraction version requirements in the contract.
5. Refresh the agent workspace to see stored results. Critical recommendations remain pending clinical review.

All `/api/v1` endpoints use the configured bearer token. Worker credentials belong on the worker/server side. This prototype has a shared workspace token, not individual patient accounts or clinician permissions.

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

The tests use temporary document storage and mocked model-provider transports. They do not validate live gateway/AWS access or clinical extraction accuracy. Container verification requires Docker; see the [deployment guide](docs/deployment.md) for build/run commands, Qovery settings and required target configuration.

## Storage and deployment

Run one process and one replica with persistent `DATA_DIR`. Replacing extraction invalidates existing guideline results. Deleting a document removes its original PDF and saved results. The repository and Docker build ignore uploaded documents, secrets and generated data.

The deployment target is the provided [Qovery organization](https://console.qovery.com/organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/overview) on AWS. Deployment files are prepared; no cloud resources have been created. Use the team's repository above with the root Dockerfile. The project still needs an authenticated Qovery session and selected cluster/project/environment. Live gateway inference has passed locally and must be checked again from the deployed service. Direct AWS model credentials are only needed if selecting Bedrock instead of the supplied gateway.

The [worklog](worklog.md) tracks current ownership, decisions, checks and unfinished work.
