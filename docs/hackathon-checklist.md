# Qovery hackathon delivery checklist

Sources: [team space](https://hackathon2026.qovery.com/team) and [public challenge descriptions](https://hackathon2026.qovery.com/#challenges), inspected on 2026-11-28. The authenticated team submission status was not accessed; completion below must be backed by the stated evidence. Challenge links must be submitted before 18:00 Paris time. The main project also needs its Devpost submission by 18:00.

Thryve is excluded at the user's request. It is optional and is not one of the three Qovery challenges. Use synthetic or public medical documents; the event prohibits personal patient data.

## Confirmed deployment target

| Item | Verified value |
| --- | --- |
| Organization | `ce33faa5-2aec-4d8b-b828-a0db95a02e78` |
| Team project | `team-Doctineers`, ID `a22c13c8-2df0-4266-9f70-1ba57b3e75ae` |
| Environment | `Firstbuild`, ID `85bc093c-7fc1-4f65-aad7-0bbf27655ff5`, mode `PRODUCTION` |
| Environment contents | `mo-api` DEPLOYED, application ID `39f3061b-32fe-4a55-a519-c3d1e68a4dc6` |
| AWS cluster | `Hackathon Cluster 1`, ID `3bfa4a28-1a52-43f3-8e9e-be96c027ec0d` |
| Region / cluster state | `eu-west-3` / `DEPLOYED` |
| Git source | `abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers`, `main` |
| Local verification | Current delete-all validation passed 13 browser workflows and 21 targeted account/reset/ingestion/journey tests; earlier full parser verification covered all 20 synthetic PDFs. Teammate source PDFs and handoff exports are included under demo/. Existing live data is preserved. Live gateway chat previously returned HTTP 200 and READY with claude-sonnet |
| Integrated source | Extraction and UI improvements from [PR #1](https://github.com/abdul-basit-ai/Aws-Alan-Qovery-Hackathon---Doctineers/pull/1) are integrated into `main` at the user's request |

The CLI is authenticated in the approved host execution context. The earlier unauthenticated result came from the restricted execution context and is superseded. No custom organization skill preset applies. The infrastructure Blueprint catalog was inspected; no separate managed database or bucket is needed for the current single-instance SQLite design.

## Deployment plan

- Add a `mo-api` application in existing Firstbuild from the team's repository, using the root Dockerfile and branch main.
- Use internal HTTP port 8000, bind 0.0.0.0, and expose a Qovery HTTPS URL.
- Run one worker and one replica, initially 500 millicores and 512 MiB memory.
- Mount a persistent volume at `/data`, initially 10 GiB, writable by UID/GID 10001. Use Recreate rollout for the single-volume application.
- Set APP_ENV=production, DATA_DIR=/data, MAX_UPLOAD_MB=20 and LLM_PROVIDER=gateway. Configure the supplied gateway URL and claude-sonnet model; put the application key in a Qovery secret. Align the challenge's HACKATHON_AI_BASE_URL/HACKATHON_AI_KEY names with the application's GATEWAY_BASE_URL/GATEWAY_API_KEY settings through supported aliases or code configuration before deployment.
- Create a separate APP_API_TOKEN secret for workspace access. This is not the gateway application key. Provide the jury a way to use the workspace without exposing gateway credentials.
- Configure public liveness `/health/live` and readiness `/health/ready` probes on port 8000.
- Verify Qovery's Git-provider access to this repository. Connected GitHub access in the coding tool does not establish Qovery's GitHub authorization.
- Build, deploy, watch readiness, and exercise upload, document persistence and Claude from the public URL.

The user authorized deployment of this prepared plan. Release `6f0a1f1` is serving publicly with initial context PDFs for answer-based reviews, restored compact formatting, anonymous doctor evidence, follow-up and the Alan logo; readiness, new protected routes and exact static assets pass. Qovery recovered from its503outage and confirms the exact commit DEPLOYED. Public account, upload/extraction, original PDF and recommendation workflows pass. Automatic deployment and PR previews remain disabled. Patient accounts, extraction, bulk deletion and teammate DXA/FIB-4 prevention rules are integrated into main. Additional guideline matching remains a team integration point.

Environment evidence: [Firstbuild Console](https://console.qovery.com/organization/ce33faa5-2aec-4d8b-b828-a0db95a02e78/project/a22c13c8-2df0-4266-9f70-1ba57b3e75ae/environment/85bc093c-7fc1-4f65-aad7-0bbf27655ff5/general).

## Challenge 01: Live on Qovery

- [x] Publish application source with Dockerfile.
- [x] Identify the team's ready AWS cluster and production environment.
- [x] Create and successfully deploy the application in the team project.
- [x] Verify the [public app URL](https://z85bc093c-z71d7918a-gtw.z3bfa4a28.rustrocks.me) works.
- [ ] Keep the deployment available and recheck it before the 18:00 judging deadline.
- [ ] Submit the Qovery environment Console link and public app URL in team space.

## Challenge 02: Claude in production

- [x] Implement gateway-based Claude feature and verify it locally using the application key.
- [x] Configure gateway variables and application-key secret on the Qovery service.
- [x] Verify a real model response from the deployed worker API: `POST /api/v1/agent/chat` returned HTTP 200, READY, model `claude-sonnet`.
- [ ] Provide a jury-accessible Claude feature demonstration; the patient UI currently uses the deterministic prevention rules.
- [ ] Submit the Qovery service Console link and public feature URL in team space.
- [ ] Demonstrate the feature to the jury. Local inference alone does not complete this challenge.

Keep the coding and application credentials separate. The event reserves 30 dollars for the application within the team's 150-dollar total and provides no top-ups. Keep model output bounded; current max_tokens is 1200, meeting the page's recommendation of at least 1024 for thinking-capable responses.

## Challenge 03: Ship like a team

- [ ] Verify Qovery's Git integration can receive pull-request events.
- [ ] Enable pull-request preview environments for this application.
- [x] Open a reviewable PR: PR #1 contains the PDF extraction and workspace improvements, subsequently integrated into main at the user's request.
- [ ] After preview integration is enabled, open a subsequent demonstration PR and verify that Qovery deploys its preview environment. PR #1 had no preview environment.
- [ ] Verify the preview URL works with separate preview storage.
- [ ] Submit the preview-environment Console link and the GitHub PR link in team space. Retain the preview URL for the demo.

Do not merge or close the demonstration PR before evidence is reviewed if doing so would remove the preview environment.

## Final evidence and retention

- [ ] Check all three team-space submissions are present and correct before 18:00; track review feedback.
- [ ] Submit the main hackathon project on Devpost before 18:00.
- [ ] Retain the repository and allowed demo artifacts. The event says hosted applications, databases and AI keys are deleted on Monday 30 November.

The team page can be read publicly for instructions, but submission status and forms require the team's authenticated browser session. Do not claim a submitted or verified challenge without that evidence.

The requested redeployment of4adb663 succeeded with the shared doctor inbox/history and compact UI. Read-only public verification confirmed readiness, role/password schema, authenticated doctor-route protection and exact static content. Previous functional checks were not repeated. Challenge submissions and preview-environment work remain separate outstanding tasks.
