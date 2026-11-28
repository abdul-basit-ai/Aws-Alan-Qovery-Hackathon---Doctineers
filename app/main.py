import json
import os
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from app import ingestion, llm, prevention
from app.schemas import AnswerRequest, ChatRequest, Document, Extraction, Matching
from app.storage import DocumentMissing, ExtractionChanged, ExtractionMissing, ExtractionReset, Store


class BodyLimitMiddleware:
    def __init__(self, app, upload_limit: int):
        self.app = app
        self.upload_limit = upload_limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        is_upload = scope["path"] == "/api/v1/documents" and scope["method"] == "POST"
        limit = self.upload_limit + 65536 if is_upload else 2 * 1024 * 1024
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > limit:
                await JSONResponse({"detail": "Request body exceeds the configured limit."}, status_code=413)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, bounded_receive, send)


def create_app() -> FastAPI:
    environment = os.getenv("APP_ENV", "development").strip().lower()
    token = os.getenv("APP_API_TOKEN", "").strip()
    if environment != "development" and not token:
        raise RuntimeError("APP_API_TOKEN is required outside development.")
    try:
        upload_limit = int(os.getenv("MAX_UPLOAD_MB", "20")) * 1024 * 1024
        if not 1024 * 1024 <= upload_limit <= 100 * 1024 * 1024:
            raise ValueError()
    except ValueError:
        raise RuntimeError("MAX_UPLOAD_MB must be an integer between 1 and 100.") from None
    store = Store(os.getenv("DATA_DIR", "./data"))

    @asynccontextmanager
    async def lifespan(application):
        await run_in_threadpool(store.initialize)
        yield

    application = FastAPI(title="Mo Preventive Intelligence API", version="0.1.0", lifespan=lifespan)
    application.state.store = store
    application.add_middleware(BodyLimitMiddleware, upload_limit=upload_limit)
    security = HTTPBearer(auto_error=False)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
        if token and (credentials is None or not secrets.compare_digest(credentials.credentials.encode(), token.encode())):
            raise HTTPException(status_code=401, detail="A valid API token is required.", headers={"WWW-Authenticate": "Bearer"})

    @application.middleware("http")
    async def response_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.url.path in {"/docs", "/docs/oauth2-redirect", "/redoc"}:
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        response.headers["Cache-Control"] = "no-store"
        return response

    @application.exception_handler(DocumentMissing)
    async def missing_document(request, exception):
        return JSONResponse({"detail": "Document not found."}, status_code=404)

    @application.exception_handler(ExtractionMissing)
    async def missing_extraction(request, exception):
        return JSONResponse({"detail": "Submit an extraction result before matching."}, status_code=409)

    @application.exception_handler(ExtractionChanged)
    async def outdated_extraction(request, exception):
        return JSONResponse({"detail": "Extraction changed. Fetch its current version and recompute matching."}, status_code=412)

    @application.exception_handler(ExtractionReset)
    async def reset_extraction(request, exception):
        return JSONResponse({"detail": str(exception)}, status_code=409)

    @application.exception_handler(sqlite3.Error)
    @application.exception_handler(OSError)
    async def unavailable_storage(request, exception):
        return JSONResponse({"detail": "Document storage is temporarily unavailable."}, status_code=503)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, exception):
        errors = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]} for error in exception.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @application.get("/health/live")
    def live():
        return {"status": "ok"}

    @application.get("/health/ready")
    def ready():
        store.ready()
        return {"status": "ready"}

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])

    @router.get("/capabilities")
    def capabilities():
        provider = llm.provider()
        configured = llm.is_configured()
        return {
            "extraction": ingestion.parser_available(),
            "matching": False,
            "assessment": True,
            "bedrock": provider == "bedrock" and configured,
            "claude": configured,
            "llm_provider": provider,
        }

    @router.post("/documents", response_model=Document, status_code=201)
    async def upload(file: UploadFile = File(...)):
        try:
            filename = (file.filename or "document.pdf").replace("\\", "/").split("/")[-1]
            filename = re.sub(r"[\x00-\x1f\x7f]", "", filename)[:200]
            if not filename.lower().endswith(".pdf"):
                raise HTTPException(status_code=415, detail="Upload a PDF document.")
            content = await file.read(upload_limit + 1)
            if len(content) > upload_limit:
                raise HTTPException(status_code=413, detail="PDF exceeds the configured upload limit.")
            if not re.match(rb"%PDF-\d\.\d", content[:8]):
                raise HTTPException(status_code=415, detail="The file does not have a valid PDF signature.")
            document = ingestion.new_document(filename, len(content))
            return await run_in_threadpool(store.create, document, content)
        finally:
            await file.close()

    @router.get("/documents")
    def list_documents():
        return {"documents": store.list()}

    @router.delete("/extractions")
    def clear_extractions() -> dict[str, int]:
        return {"documents_reset": store.clear_extractions()}

    @router.get("/documents/{document_id}", response_model=Document)
    def get_document(document_id: UUID):
        return store.get(str(document_id))

    @router.get("/documents/{document_id}/file")
    def get_file(document_id: UUID):
        store.get(str(document_id))
        path = store.file_path(str(document_id))
        if not path.is_file():
            raise HTTPException(status_code=503, detail="The original document is unavailable.")
        return FileResponse(path, media_type="application/pdf", filename=f"{document_id}.pdf")

    @router.delete("/documents/{document_id}", status_code=204)
    def delete_document(document_id: UUID):
        store.delete(str(document_id))
        return Response(status_code=204)

    @router.get("/documents/{document_id}/extraction", response_model=Extraction)
    def get_extraction(document_id: UUID, response: Response):
        result = store.result(str(document_id), "extraction")
        if result is None:
            raise HTTPException(status_code=404, detail="Extraction is not available yet.")
        response.headers["ETag"] = store.extraction_etag(result)
        return result

    @router.put("/documents/{document_id}/extraction", response_model=Extraction)
    def put_extraction(document_id: UUID, extraction: Extraction, response: Response):
        payload = extraction.model_dump(mode="json")
        store.save_extraction(str(document_id), payload)
        response.headers["ETag"] = store.extraction_etag(payload)
        return payload

    @router.post("/documents/{document_id}/extract", response_model=Extraction)
    def extract_document(document_id: UUID, response: Response):
        try:
            payload, _ = ingestion.extract_document(store, str(document_id))
        except ingestion.ParserUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        except ingestion.IngestionError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        response.headers["ETag"] = store.extraction_etag(payload)
        return payload

    @router.get("/documents/{document_id}/artifact")
    def get_artifact(document_id: UUID):
        result = store.result(str(document_id), "artifact")
        if result is None:
            raise HTTPException(status_code=404, detail="The full extraction artifact is not available yet.")
        return result

    @router.get("/documents/{document_id}/matching")
    def get_matching(document_id: UUID):
        result = store.result(str(document_id), "matching")
        if result is None:
            raise HTTPException(status_code=404, detail="Matching is not available yet.")
        return result

    @router.put("/documents/{document_id}/matching")
    def put_matching(document_id: UUID, matching: Matching, if_match: str | None = Header(default=None)):
        if if_match is None:
            raise HTTPException(status_code=428, detail="Send the extraction ETag in the If-Match header.")
        payload = matching.model_dump(mode="json")
        for recommendation in payload["recommendations"]:
            recommendation["review_status"] = "pending" if recommendation["critical"] else "not_required"
        store.save_matching(str(document_id), payload, if_match)
        return payload

    def current_assessment():
        return prevention.assess(store.assessment_inputs(), store.answers())

    @router.get("/assessment")
    def get_assessment():
        return current_assessment()

    @router.put("/assessment/patients/{patient_key}/answers/{question_id}")
    def put_answer(patient_key: str, question_id: str, payload: AnswerRequest):
        if not re.fullmatch(r"[a-f0-9]{16}", patient_key):
            raise HTTPException(status_code=422, detail="patient_key must be 16 hexadecimal characters.")
        if question_id not in prevention.QUESTIONS:
            raise HTTPException(status_code=404, detail="Unknown question.")
        answer = None if payload.answer == "unknown" else payload.answer
        store.save_answer(patient_key, question_id, answer, datetime.now(timezone.utc).isoformat())
        return current_assessment()

    @router.post("/agent/chat")
    def agent_chat(payload: ChatRequest):
        context = None
        if payload.document_id is not None:
            try:
                document_id = str(UUID(payload.document_id))
            except ValueError:
                raise HTTPException(status_code=422, detail="document_id must be a UUID.") from None
            extraction = store.result(document_id, "extraction")
            if extraction is None:
                raise HTTPException(status_code=409, detail="This document is awaiting extraction.")
            context = json.dumps(extraction, ensure_ascii=False)
            if len(context) > 100000:
                raise HTTPException(status_code=413, detail="Document extraction is too large for chat context.")
        try:
            return llm.chat(payload.message, context)
        except llm.ClaudeUnavailable:
            raise HTTPException(status_code=503, detail="Claude is unavailable. Check the configured model provider and credentials.") from None

    application.include_router(router)
    web = Path(__file__).resolve().parent.parent / "web"
    if web.is_dir():
        application.mount("/", StaticFiles(directory=web, html=True), name="web")
    return application


app = create_app()
