# Worklog

## Goal

Prepare the Mo preventive-intelligence API, agent UI, and AWS/Qovery deployment foundation so the team can connect PDF extraction and guideline matching later.

## Current instructions

- The initial inspection-only instruction was superseded by explicit authorization to delegate API and infrastructure implementation.
- Use Python/FastAPI, confirmed by the user. Use Claude through Amazon Bedrock.
- Sample PDF extraction and clinical guideline matching remain team integration points; do not invent clinical outputs.
- Follow AGENTS.md. Add no code comments. Maintain only this worklog.
- Prepare deployment artifacts and inspect available access; no cloud resource creation in this preparation phase.
- The user supplied https://hackathon2026.qovery.com/team as the source for missing team infrastructure details; inspect it before requesting details already available there.
- The user supplied a hackathon gateway base URL and separate coding/application credentials. Use only the application credential in the app; keep actual credential values out of this worklog, docs, source files, browser code and logs.
- The user selected https://github.com/abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers as the shared source repository. Preserve any teammate work and exclude credentials, uploaded documents, databases and local logs.

## Owners

- Root: assembler, shared integration contract, Bedrock adapter, README, final validation and this worklog; now owns gateway adapter/facade, gateway tests and ignored local environment configuration.
- api: completed application API, schemas, persistence and API tests under app/ excluding app/bedrock.py; requirements.txt and tests/test_api.py.
- infrastructure: completed Dockerfile, .dockerignore, compose.yaml, .env.example, deploy/ and docs/deployment.md; read-only Qovery discovery.
- ui: completed web/ static agent workspace and docs/ui.md.

## Unfinished work

- [x] Implement document intake, processing status and explicit extraction/matching integration contracts.
- [x] Implement agent UI against the API.
- [x] Implement configurable Bedrock adapter without fabricating responses.
- [x] Prepare Docker and Qovery/AWS deployment instructions and access findings.
- [x] Run integrated API tests and available container/UI checks.
- [x] Receive gateway URL, application credential and confirmed model alias from the team setup snippets.
- [x] Add explicit gateway provider, update API/UI/docs and test without consuming coding credentials.
- [ ] Receive sample PDFs.
- [x] Verify live gateway inference through the local app using approved network execution. Direct AWS region/credentials and boto3 are only needed if switching to the optional direct Bedrock provider.
- [x] Select and inspect the Git remote; repository is empty and the connected GitHub account has write access.
- [x] Publish the checked application source to the selected repository.
- [ ] Select AWS/Qovery cluster/project/environment after the team authenticates.
- [ ] Build and run the container where Docker is available; browser visual verification remains outstanding.
- [ ] Connect the team's PDF extraction and guideline matching components; clinical review authorization is a later component.

## Decisions

- FastAPI plus static HTML/CSS/JavaScript provides one deployable service and a small integration surface for the hackathon.
- SQLite and local document storage use one mounted data directory and one service instance; scaling requires a shared database and object storage.
- Protected API endpoints use an optional local development token, required in deployed mode; uploads and patient content never appear in application logs.
- Extraction and guideline matching endpoints accept validated results from the team's workers; pending integrations are visibly unavailable, never simulated as complete.
- Direct Bedrock credentials use the AWS SDK credential chain and remain server-side. The later gateway configuration supersedes direct AWS as the selected local provider; provider-specific settings remain explicit.
- Authenticated original-PDF download was added to allow extraction workers to retrieve uploads without shared filesystem access. All three lanes were notified directly.
- Bedrock uses one attempt with five-second connection and forty-second read timeouts to fit the initial gateway timeout budget.
- Matching submissions must identify their extraction using its strong ETag in If-Match. The API checks and writes atomically, rejects stale results, and prevents old calculations from being accepted after extraction replacement. UI and infrastructure owners were notified.
- The supplied credentials belong to the hackathon gateway rather than the direct AWS credential chain. An explicit gateway provider preserves direct Bedrock without silently falling back between billing paths. User setup snippets confirm bearer authentication and the claude-sonnet alias; live API compatibility is now verified locally.

## State

- Workspace initially contained the diagram and output artifacts, with no application or Git repository.
- Node, Python and Qovery CLI are available. AWS CLI and Docker were not found on PATH. Cloud access is unverified.
- AGENTS.md was read. All three implementation agents completed their separate lanes, which root integrated.
- The Bedrock adapter uses Converse with bounded timeouts, explicit unavailable errors and no simulated response. A local virtual environment is available with existing system packages.
- Read-only Qovery inspection reports no authenticated CLI session. Docker and AWS CLI are absent from PATH; no AWS environment configuration or local AWS configuration directory was found. Cloud resources have not been modified.
- Infrastructure artifacts are complete and static YAML/JSON invariants pass. A Docker build cannot be verified on this host.
- Six Bedrock adapter tests passed using a mocked SDK. Network policy blocked boto3 installation; live AWS calls remain unverified. The application explicitly reports unavailable rather than fabricating replies.
- All 17 tests passed together: 11 API integration tests and six mocked Bedrock adapter tests. API coverage includes auth, upload bounds, original download, persistence, provenance validation, stale matching rejection, clinical review enforcement and deletion.
- UI syntax, DOM references, unique IDs, static routes and MIME checks passed. Root verified docs/OpenAPI, no-store responses, JSON/YAML and absence of Python comments. Interactive visual rendering is not verified because the browser automation runtime is unavailable.
- README.md, docs/integration-contract.md and docs/deployment.md are the team handoff. No sample PDFs were parsed, no real model inference was run and no cloud resources were deployed.
- Team portal inspection was attempted with both available web fetch tools; both reported the URL inaccessible. A direct local HTTPS request was blocked by the sandbox network policy. Portal contents and authentication requirements remain unverified; the user needs to share the relevant non-secret page text or screenshots for review.
- Gateway base URL, application key and claude-sonnet alias are saved only in ignored local .env. Coding key is not stored or used. Gateway adapter, facade, provider-aware capabilities/UI and deployment documentation are implemented.
- The user also supplied a Codex Responses API configuration. It clarifies the separate coding-tool integration; no global Codex settings or CODEX_HOME were changed.
- scripts/run_local.py loads only allowlisted .env settings, preserves process environment precedence, and binds the app to localhost. No secrets are printed. Containers continue to obtain configuration from their service environment.
- After the user reported enabling network access, HTTPS was retried and still failed with PermissionError/Windows10013 in this execution environment. No live gateway model call succeeded and no key validity or budget balance was independently verified.
- All 28 tests pass: 13 API integration tests, six mocked direct Bedrock tests, eight gateway transport tests and one local environment-loading test. UI provider-state tests and syntax checks pass. Gateway checks verify no coding-key or AWS fallback, sanitization, incomplete-response rejection and no redirect credential forwarding.
- The user's foreground launch started and shut down cleanly; no crash was shown and the shutdown-signal source cannot be determined from the log. No application change was required.
- After approval-policy capabilities changed, approved execution outside the network-restricted sandbox started the existing app as a hidden background process, PID 22260, listening on http://127.0.0.1:8000. Startup logs are output/mo-server.out.log and output/mo-server.err.log.
- Live verification passed: readiness HTTP 200/ready, UI HTTP 200, and agent chat HTTP 200 with claude-sonnet returning exactly READY. Only a synthetic test prompt was sent, using the application key. Earlier network-blocked verification limits are resolved for this approved execution path; deployment and Docker remain outstanding.
- Root notified API, UI and infrastructure peers of the live result and reconciled README, integration contract and deployment documentation. The local server remains running for the user.
- GitHub inspection verified the selected public repository has no existing branches; git ls-remote also returned no refs. Local Git was initialized on main and origin points to the user-supplied repository. Git metadata/network operations required approved execution outside the restricted sandbox; no global Git safety settings were changed.
- The initial source commit used an explicit file allowlist and passed a staged-content secret audit across 28 files. Git ignore checks confirm .env, data, output logs and the virtual environment are excluded.
- Initial application commit 5c3f2f9 was successfully pushed to origin/main in the user-selected repository. Local main tracks origin/main. The published app includes the 28 passing tests and the verified gateway integration; no clinical PDFs, credentials or runtime data were published.
