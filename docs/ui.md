# Mo agent workspace

The workspace is served by FastAPI at `/`. It uses local HTML, CSS and JavaScript with no frontend build step or third-party assets.

## Workflow

1. Open the app and use the connection button to enter `APP_API_TOKEN`. Local development without a configured token connects automatically.
2. Upload one PDF using the document drop zone or file picker. The API validates the actual file and configured size limit. A successful upload is explicitly marked as awaiting extraction.
3. Select a document to see its saved status, download its original PDF, or delete it and its results. Deletion requires confirmation.
4. Use Refresh after a worker submits extraction or matching results. The extracted data view shows pages, observations, source quotes and extraction warnings. The evidence view shows recommendations and guideline sources.
5. When Claude is configured, ask Mo a question. The composer identifies the selected provider as the hackathon gateway or Amazon Bedrock. Only the selected document’s saved extraction is included as context. If there is no extraction, the conversation explicitly identifies that no document context is attached. Each request is independent; visible chat history is not sent to the model.

Critical recommendations always display clinical review pending. The UI provides no approval action. A configured provider means the server has configuration, not that model access has been verified. Access is checked when a message is sent. Errors are shown without invented replacement responses.

## Integration

All data comes from the endpoints in `docs/integration-contract.md`. The UI enables chat using the `claude` capability and labels it using `llm_provider`, which is `gateway` or `bedrock`. It falls back to the `bedrock` capability only when an older API omits the `claude` boolean. Document lists use `{documents: [...]}`, and API errors use `{detail: string | array}`. Gateway addresses and provider credentials remain server-side and never enter the browser. API source files and deployment files are owned by the other implementation lanes.

Static files are `/index.html`, `/styles.css` and `/app.js`. Requests use the same origin, carry the API bearer token in an authorization header and disable browser request caching. Download requests use authenticated fetch and temporary object URLs.

The token, document results and conversation exist only in page memory. There are no localStorage, sessionStorage, analytics, external fonts or external scripts. API values are rendered with DOM text nodes. Guideline links accept only HTTP and HTTPS URLs and open with `noopener noreferrer`.

## Validation

Run `node --check web/app.js`. In the running app, check disconnected and connected states, upload rejection and success, document switching, extraction and matching results, refresh, authenticated download, deletion cancellation and confirmation, and configured/unconfigured chat for both providers. Test the layout at phone, tablet and desktop widths. Tab navigation supports left/right arrows and Home/End. API outcomes require the running backend; live Claude replies require working access to the selected provider.

Implemented checks passed: JavaScript syntax, unique HTML IDs, resolution of all literal JavaScript DOM references, absence of inline scripts and styles, and HTTP 200 with correct MIME types for `/`, `/styles.css` and `/app.js` through FastAPI TestClient. Browser rendering and interactive visual checks remain unverified in this environment.
