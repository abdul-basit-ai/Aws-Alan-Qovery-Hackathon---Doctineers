# Deployment

This foundation runs the FastAPI API and agent UI in one container. It stores SQLite and uploaded PDFs under `DATA_DIR`. The current design requires one Uvicorn worker, one running replica and a persistent block volume. Extraction workers and guideline matching integrate through the authenticated API in [integration-contract.md](integration-contract.md).

## Verified access on 2026-11-28

- Qovery CLI is installed and authenticated in the approved host execution context. The earlier restricted-context unauthenticated result is superseded.
- The selected organization is `ce33faa5-2aec-4d8b-b828-a0db95a02e78`.
- CLI network connections are blocked in the restricted sandbox; approved host execution has verified read-only Qovery API access.
- Docker and AWS CLI were not found locally. The container built successfully on Qovery and runs on the AWS Paris cluster.
- The user supplied the hackathon gateway URL and separate coding/application keys. Application configuration uses only the application key. A live request through the local chat API passed with HTTP 200 and an exact READY response from claude-sonnet after approved execution outside the network-restricted sandbox.
- The initial application commit `5c3f2f9` was published to `main` in `abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers`. Read-only discovery verified the team-Doctineers project, empty Firstbuild production environment and deployed Hackathon Cluster 1 in eu-west-3; see [hackathon-checklist.md](hackathon-checklist.md) for resource IDs and challenge acceptance criteria.
- Created `mo-api` (`39f3061b-32fe-4a55-a519-c3d1e68a4dc6`) in Firstbuild with persistent storage, production settings and gateway secret aliases. The first build hit Docker Hub rate limiting; the retry uses the verified Docker official Python image on public ECR. Release `6f0a1f1aa4843e097d0298dd675baac9392993e0` is DEPLOYED and serving publicly. Public readiness, doctor-role/password schema, protected review/follow-up routes and exact HTML/JavaScript/CSS/Alan-logo content were verified after rollout. Qovery recovered from its temporary503outage; the retry confirms the exact deployed commit, successful15-second build,48-second application rollout and17-second router update. The optional live sample-PDF upload check was blocked by automatic approval review; the completed isolated local PDF/workflow checks stand.

## Live service

The live application runs commit `6f0a1f1`, redeployed on the user's explicit request. It includes initial same-patient context PDFs for answer-based clinical reviews, retained initial reports through follow-up, the restored priorities-first compact layout, expandable patient replies, anonymized doctor PDFs and bundles, doctor-owned follow-up, Alan logo, four-character passwords, shared doctor reviews and resolver-only history. Future deployments still require an explicit request.

[Open Mo](https://z85bc093c-z71d7918a-gtw.z3bfa4a28.rustrocks.me) or [open Firstbuild in Qovery](https://console.qovery.com/organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/project/a22c13c8-2df0-4266-9f70-1ba57b3e75ae/environment/85bc093c-7fc1-4f65-aad7-0bbf27655ff5/general). New accounts start empty. Documents and Profile both offer confirmed removal of all PDFs and derived results, retaining the account and manually entered profile.

A controlled service restart preserved the synthetic account session, manual demographics, two original PDFs and their extractions. The public browser then verified cancel and confirm for Delete all documents, preserving the manual profile and removing only the test PDFs. Signup, CSRF enforcement and logout also passed.

Deployment is manual: automatic deployment and PR previews are disabled. Git cloning succeeded, but GitHub webhook/PR integration has not been verified. Documentation-only updates after the deployed code commit do not trigger a rebuild.

## Local start

Install Python 3.12 and the application dependencies, then start the application from the repository root:

```powershell
python -m pip install -r requirements.txt
$env:APP_ENV='development'
$env:DATA_DIR='./data'
python scripts/run_local.py
```

Open `http://127.0.0.1:8000`. Set `APP_API_TOKEN` before starting if local API requests should require authentication. The launcher loads allowlisted settings from the ignored `.env` and preserves existing process environment values. A direct `uvicorn` launch does not automatically load `.env`.

## Container start

If `.env` does not exist, copy `.env.example`; preserve existing application credentials when it does. Set a nonempty random `APP_API_TOKEN`. The example selects gateway mode; configure `GATEWAY_API_KEY` with the team's application key. Keep `.env` out of Git. Docker Compose loads `.env`; its service configuration forces `APP_ENV=production` and `DATA_DIR=/data`.

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
docker compose config --quiet
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

Complete `.env` before running the Compose commands. The named `mo-data` volume persists across container recreation. Do not run `docker compose down --volumes` when retaining uploaded files or extraction results. The container runs as UID/GID `10001`, with a read-only root filesystem and writable `/data` and `/tmp`.

The Docker build context is an allowlist of application Python and web assets plus requirements. It excludes PDFs, `.env`, AWS files, databases, output artifacts, tests and local tool directories. No credentials are baked into the image.

## Configured Qovery target

These settings are configured on the existing Qovery service through the CLI/API. The repository does not use a Qovery manifest.

| Setting | Value |
| --- | --- |
| Organization | `ce33faa5-2aec-4d8b-b828-a0db95a02e78` |
| Cloud | Hackathon Cluster 1 on AWS, eu-west-3, DEPLOYED |
| Project / environment | team-Doctineers / Firstbuild (PRODUCTION) |
| Application | `mo-api` |
| Source | `https://github.com/abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers`, branch `main` |
| Build | Dockerfile at repository root, root build context |
| Process | Image default command, one Uvicorn worker |
| Internal port | `8000`, HTTP |
| Public access | HTTPS through Qovery for the UI and token-protected API |
| CPU / memory | Initial estimate: 500 millicores / 512 MiB, adjust after measurement |
| Minimum / maximum replicas | `1` / `1` |
| Persistent storage | Initial estimate: 10 GiB fast SSD mounted at `/data` |
| Container identity | UID `10001`, GID `10001` |
| Volume permissions | `/data` must be writable by UID/GID `10001` after mounting |
| Liveness | HTTP GET `/health/live`, port `8000`, initial delay 10 s, interval 30 s, timeout 5 s, failure threshold 3 |
| Readiness | HTTP GET `/health/ready`, port `8000`, initial delay 5 s, interval 10 s, timeout 5 s, failure threshold 3 |
| Rollout | `deployment.update_strategy.type=Recreate`, preserving the same volume |

Qovery persistent volumes cannot be shared between replicas. Verify volume ownership and readiness before accepting uploads; image directory ownership does not guarantee mounted-volume ownership. Keep one active writer during rollouts. If the target cannot satisfy this, resolve storage configuration before deployment. The settings above follow the [application configuration](https://www.qovery.com/docs/configuration/application) and [health check documentation](https://www.qovery.com/docs/configuration/service-health-checks).

The `Recreate` strategy terminates the old process before replacing it, so deployment has a brief interruption. The Bedrock adapter uses one bounded inference attempt with a 5-second connection timeout and a 40-second read timeout, without automatic retries. Provider failures are surfaced to the caller. Qovery request/read timeouts are set to 120 seconds for extraction and bounded model calls. See [service advanced settings](https://www.qovery.com/docs/configuration/service-advanced-settings).

## Service variables and secrets

| Name | Qovery treatment | Value |
| --- | --- | --- |
| `APP_ENV` | Service variable | `production` |
| `APP_API_TOKEN` | Service secret | Team-generated random token |
| `DATA_DIR` | Service variable | `/data` |
| `MAX_UPLOAD_MB` | Service variable | `20` |
| `LLM_PROVIDER` | Service variable | `gateway` for the hackathon gateway; `bedrock` for direct AWS access |
| `GATEWAY_BASE_URL` | Service variable, gateway only | `https://ze800a795-zaa24ca99-gtw.qovery.dev` |
| `GATEWAY_API_KEY` | Service secret, gateway only | Team application key; never the coding key |
| `GATEWAY_MODEL_ID` | Service variable, gateway only | `claude-sonnet` |
| `AWS_REGION` | Service variable, direct Bedrock only | Confirmed Bedrock endpoint region |
| `BEDROCK_MODEL_ID` | Service variable, direct Bedrock only | Claude model ID or inference profile ID/ARN accessible to the application identity |

## Hackathon gateway

The application uses an explicit provider selection and never silently switches providers. `LLM_PROVIDER=gateway` calls `/v1/messages` under `GATEWAY_BASE_URL` using `Authorization: Bearer`, `anthropic-version: 2023-06-01` and the configured model alias. The provider uses a bounded response budget of 1,200 tokens. Gateway mode does not require AWS credentials or boto3 at application runtime; the gateway is responsible for its own upstream model access.

The Messages route and `claude-sonnet` model alias have been verified through both local and deployed apps. The deployed `POST /api/v1/agent/chat` returned HTTP 200 with READY using only the application key. The setup's `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_MODEL` are coding-tool settings, not this application's configuration names. Use the separate application key for `GATEWAY_API_KEY`; no Codex-specific configuration is needed for the app.

Store `GATEWAY_API_KEY` as a Qovery service secret when deploying. Keep `APP_API_TOKEN` separate: it protects the legacy worker API. Patient UI users sign up and log in with their own credentials. The gateway key is never sent to the browser. Confirm network reachability and a minimal non-patient prompt before claiming the model connection works.

## Optional direct AWS credentials

Only when selecting `LLM_PROVIDER=bedrock`, configure direct AWS credentials. Prefer a dedicated workload IAM role exposed through the AWS SDK credential chain. The cluster administrator must confirm the application's service-account identity and role binding; Qovery's cluster-management permissions do not automatically grant the application Bedrock permissions. If role-based credentials are unavailable, supply `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and, when applicable, `AWS_SESSION_TOKEN` as service secrets. Temporary credentials expire and require replacement. Never put credentials in Git or browser code.

For Docker Compose, standard AWS environment credentials can be added to the local ignored `.env`. A host AWS profile is not automatically available inside the container. A direct local Python process can use the normal AWS profile/session configuration.

## Direct Bedrock permissions

This section applies only to direct Bedrock mode. `deploy/bedrock-policy.template.json` is an IAM permissions template, not an applied policy. Replace its resource placeholder with exact ARNs for the selected target. Non-streaming Converse requires `bedrock:InvokeModel`; this adapter does not need streaming, model-management or broad administrator permissions. See [AWS Converse permissions](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html).

For direct model invocation, use the specific foundation-model ARN in the chosen region. For an inference profile, enumerate the profile ARN and the underlying foundation-model ARNs in every region that profile can route to. If using an application inference profile, include the applicable application and underlying profile resources as required by AWS. Do not replace the placeholder with `*`. The identity also needs the selected model available in its account. Check the target against [AWS inference profile prerequisites](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html) before attaching the policy.

The policy does not create a role, trust relationship, model subscription or workload-identity binding. Those depend on the existing AWS cluster and account. Region/model configuration alone is not evidence that access works; verify a minimal non-patient prompt once credentials are supplied.

## Read-only discovery after sign-in

A team member can authenticate with `qovery auth` in their own terminal. Once signed in, these read-only requests discover the selected organization resources:

```powershell
qovery auth status --json
qovery api organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/project -H 'User-Agent: QoverySkill/qovery-deploy (version:ed7ee9b; https://github.com/Qovery/qovery-skills)'
qovery api organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/cluster -H 'User-Agent: QoverySkill/qovery-deploy (version:ed7ee9b; https://github.com/Qovery/qovery-skills)'
qovery api organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/blueprint/catalog -H 'User-Agent: QoverySkill/qovery-deploy (version:ed7ee9b; https://github.com/Qovery/qovery-skills)'
```

Check the organization Blueprint catalog before provisioning any additional storage, database or queue. No external database, S3 bucket or queue is required by the current application. Future multi-replica operation requires shared metadata storage and object storage plus corresponding API changes.

## Deployment acceptance

1. Confirm an accessible Git repository and commit containing the tested application files.
2. Confirm an existing ready AWS cluster, project, environment and persistent-volume settings.
3. Configure the application secrets and explicit model provider without exposing secret values in build or request logs.
4. Build the image and verify readiness, UI assets and token-protected API access.
5. Upload a synthetic PDF, retrieve it through the authenticated file endpoint and submit synthetic extraction/matching results using the integration contract.
6. Restart the service and verify the same document and results persist; then remove the synthetic test document.
7. Verify unauthenticated API requests fail and the selected model provider returns an actual answer to a minimal non-patient prompt.

The patient UI now uses username/password accounts with HttpOnly session cookies and account-isolated stores under DATA_DIR/accounts. Keep the entire DATA_DIR volume persistent, including accounts.sqlite3. Serve HTTPS and preserve the external Host header at the ingress; production origin verification expects HTTPS on that host without trusting arbitrary forwarded headers. APP_API_TOKEN still protects the separate legacy worker workspace and is required in production. New patient accounts do not inherit legacy documents. Doctor review roles are deployed; professional identity verification, password recovery and broader production identity administration remain outside this prototype.

Verify signup/login/logout from the public HTTPS origin, upload and preview a synthetic PDF, and confirm a second account cannot read it. The jury can create an account; do not expose the worker token or gateway key in the patient UI. The combined recommendation dashboard uses the integrated rules; the separate worker Claude API returned a real model response in the deployed environment. A patient-facing Claude interaction and jury demonstration are still outstanding for the gateway challenge.

## Initial cloud build

The Dockerfile uses the [Docker official Python image on public ECR](https://gallery.ecr.aws/docker/library/python), pinned by digest, because the shared builder encountered Docker Hub HTTP 429 rate limiting. The application runs as UID/GID 10001. Qovery keeps the root filesystem writable for multipart temporary files; persistent accounts and documents live only under `/data`.

Environment `HACKATHON_AI_BASE_URL` and secret `HACKATHON_AI_KEY` feed the service aliases `GATEWAY_BASE_URL` and `GATEWAY_API_KEY`. The independent service secret `APP_API_TOKEN` protects worker routes. Secrets were supplied through stdin and never committed or printed.

For local browser account testing, use `scripts/run_local.py` with development settings. Compose forces production cookie/origin checks, so patient browser flows require HTTPS termination when using that configuration.
