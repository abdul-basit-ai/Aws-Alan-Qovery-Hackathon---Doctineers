# Mo integration contract

The app is a single FastAPI service started with `uvicorn app.main:app --host 0.0.0.0 --port 8000`. It serves `web/` at `/` and exposes `/api/v1` endpoints. The root owns this contract; changes require coordination with the API, infrastructure and UI owners.

## Configuration

`APP_ENV=development`, `APP_API_TOKEN`, `DATA_DIR=./data`, `MAX_UPLOAD_MB=20`, `LLM_PROVIDER`. Gateway mode uses `LLM_PROVIDER=gateway`, `GATEWAY_BASE_URL`, `GATEWAY_API_KEY` containing the application key, and `GATEWAY_MODEL_ID=claude-sonnet`. Explicit direct Bedrock mode uses `LLM_PROVIDER=bedrock`, `AWS_REGION`, `BEDROCK_MODEL_ID` and the AWS SDK credential chain. If LLM_PROVIDER is absent the backward-compatible default is bedrock. There is no automatic provider fallback. Production requires a nonempty APP_API_TOKEN. Protected endpoints accept `Authorization: Bearer <token>`. Health endpoints are public and contain no secret values. One process and one replica are supported with persistent DATA_DIR storage.

## API

- `GET /health/live`: process health.
- `GET /health/ready`: storage readiness.
- `GET /api/v1/capabilities`: authenticated feature configuration; `extraction` indicates the local parser is installed, `matching` remains false, `claude` indicates the selected provider is configured, `llm_provider` names that provider, and legacy `bedrock` is true only for configured direct Bedrock mode. Configuration is not proof of model access. Credentials and gateway URLs are never returned.
- `POST /api/v1/documents`: multipart field `file`, PDF only; return a document object with `id`, `filename`, `size_bytes`, `status`, `created_at`, `page_count` nullable, `error` nullable. Initial status `awaiting_extraction`. Validate file signature and size, store under a generated ID.
- `GET /api/v1/documents`: returns `{documents: [...]}`.
- `GET /api/v1/documents/{id}`: document object.
- `GET /api/v1/documents/{id}/file`: authenticated original PDF download for extraction workers, returned as an attachment.
- `DELETE /api/v1/documents/{id}`: delete document and dependent results; return 204.
- `DELETE /api/v1/extractions`: clear all saved extraction, artifact and matching results in one transaction; return `{documents_reset: integer}`. Retain original PDFs, document IDs and upload metadata; reset status to `awaiting_extraction`, page_count/error to null. No offline exports or files outside the registered results are removed. The UI requires confirmation. Running local parser jobs from before the reset are rejected with 409 instead of repopulating cleared data; explicit new worker submissions after the reset remain accepted.
- `GET /api/v1/documents/{id}/extraction`: validated extraction or 404 when absent. Returns a strong quoted SHA-256 `ETag` header identifying the saved extraction content.
- `POST /api/v1/documents/{id}/extract`: run the local parser against the saved original, atomically save the validated projection and full artifact, invalidate prior matching, and return extraction plus its `ETag`. No model call. Invalid/unreadable PDFs return an actionable 422; missing parser dependencies return 503.
- `GET /api/v1/documents/{id}/artifact`: full local-parser JSON with raw/canonical/layout text, positioned words, tables, identity and dates with evidence, sections, measurements and quality notes. Returns 404 before local extraction or after an external extraction replacement. See the [extraction contract](extraction-contract.md).
- `PUT /api/v1/documents/{id}/extraction`: accept extraction result from a worker and change document status to `extracted`. Schema: `{schema_version: "1.0", pages: [{page: 1, text: "..."}], observations: [{name: "...", value: "...", unit: null, source_page: 1, source_quote: "..."}], warnings: []}`. Require positive unique page numbers and observation source_page references to actual pages. The source quote must occur in that page after whitespace normalization. Replacing extraction invalidates matching results. Returns the new extraction `ETag` header.
- `GET /api/v1/documents/{id}/matching`: validated matching result or 404.
- `PUT /api/v1/documents/{id}/matching`: accept matching result only after extraction exists. Send `If-Match` with the exact quoted `ETag` of the extraction used for calculation. Missing header returns 428; changed extraction returns 412. Re-read the extraction and recalculate after a 412 instead of retrying stale results. Schema: `{schema_version: "1.0", recommendations: [{id: "...", title: "...", rationale: "...", critical: true, evidence: [{guideline_id: "...", citation: "...", source_url: null}]}]}`. Recommendation IDs must be unique and each recommendation needs at least one evidence item. All critical recommendations carry `review_status: "pending"` on API output; noncritical ones carry `review_status: "not_required"`. No approval endpoint in this phase.
- `POST /api/v1/agent/chat`: `{message: "...", document_id: null}`; return `{reply: "...", model_id: "..."}` or an explicit 503 if selected provider configuration/access is unavailable. No fabricated fallback. Optional context is saved extraction only, no original PDF. This endpoint provides document assistance, not prevention eligibility decisions.

The UI upload pipeline calls `POST /documents`, then `POST /documents/{id}/extract` when the parser is available, and refreshes the saved results. External API clients should perform these same two steps. Upload remains a separate durable stage so an extraction failure does not lose the source or require another upload. The parser reads the newly stored PDF and has no dependency on the demo manifest or exported JSON. In the browser, pending files can be cancelled; the current upload/extraction finishes. If the browser disconnects before requesting extraction, the retained document can be extracted later with its explicit action.

## Claude adapter interface

`app/llm.py` provides `provider() -> str`, `is_configured() -> bool`, `chat(message: str, context: str | None = None) -> dict[str, str]` and `ClaudeUnavailable(Exception)`. API calls the synchronous adapter off the event loop, catches ClaudeUnavailable and returns sanitized 503. The facade reads LLM_PROVIDER and dispatches to exactly one adapter. API owns limits on message and stored extraction context.

`app/gateway.py` uses the Anthropic Messages format at `/v1/messages`, HTTPS, bearer authentication with the application key, a 1,200-token output limit and no automatic retries or redirects. It uses the existing httpx dependency, so direct AWS credentials and boto3 are unnecessary for this mode. The user's Claude Code snippet supplies the `claude-sonnet` alias and bearer-auth configuration; a live end-to-end chat request has verified this path locally. The supplied Codex snippet separately configures `/v1` Responses API for coding-tool use; Mo uses the Messages path. The coding key is not consumed by either application adapter.

`app/bedrock.py` retains the direct AWS boto3 Converse integration. Unknown providers fail closed; unavailable gateways never silently route onto direct AWS. Both paths report incomplete or missing model text as unavailable.

## Boundaries

No sample or generated clinical results are presented as real extraction. UI displays actual saved results and waiting states for missing integrations. Auth tokens remain only in page memory. Runtime document content and credentials are excluded from source control, Docker build context and logs. The explicitly authorized synthetic reference dataset under `demo/` is versioned for teammate testing and excluded from Docker. Replacing extraction through an external worker also removes any stale rich artifact. The parser and matching team use these replaceable JSON contracts; no clinical rules are implemented here.

## Limits and errors

Upload requests are limited to MAX_UPLOAD_MB plus small multipart framing overhead. Worker JSON requests are limited to 2 MiB. Chat accepts up to 8,000 characters and refuses saved extraction context larger than 100,000 characters instead of silently truncating it. Upload signature validation is an intake check; parsing, page integrity and extraction quality must be checked by the extraction worker.

Error responses use `{detail: "message"}` or a validation error list under `detail`. Validation responses omit submitted values. Authentication failure is 401; missing resources are 404; missing extraction for dependent work is 409; oversized payloads are 413; unsupported uploads are 415; schema violations are 422; storage or model-provider unavailability is 503. Public health endpoints contain no patient data. Static assets and API responses use `Cache-Control: no-store`.
