import re
import secrets
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app import ingestion, patient_views
from app.accounts import Accounts, InvalidCredentials, LoginThrottled, LOGIN_WINDOW, SESSION_TTL, Session, UsernameTaken
from app.schemas import AnswerRequest, Document, Extraction
from app.storage import Store


SESSION_COOKIE = "mo_session"
COOKIE_PATH = "/api/v1"
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=32,
                                           pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class PrivatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginPayload(PrivatePayload):
    username: Username
    password: str = Field(min_length=1, max_length=128)


class SignupPayload(LoginPayload):
    name: Name
    password: str = Field(min_length=12, max_length=128)


class ProfilePatch(PrivatePayload):
    name: Name | None = None
    age: int | None = Field(default=None, ge=0, le=120, strict=True)
    sex: Literal["female", "male", "other", "unknown"] | None = None
    date_of_birth: date | None = None

    @field_validator("date_of_birth", mode="before")
    @classmethod
    def iso_birth_date(cls, value):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
            raise ValueError("Use YYYY-MM-DD for date of birth.")
        return value

    @field_validator("date_of_birth")
    @classmethod
    def birth_date_in_past(cls, value):
        if value is not None and value > date.today():
            raise ValueError("Date of birth cannot be in the future.")
        return value

    @model_validator(mode="after")
    def require_name_if_set(self):
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Enter a name.")
        return self


def same_origin(request: Request, *, secure: bool) -> None:
    origin = request.headers.get("origin")
    scheme = "https" if secure else request.url.scheme
    if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"} or (
        origin is not None and origin != f"{scheme}://{request.url.netloc}"
    ):
        raise HTTPException(status_code=403, detail="This request must use the application origin.")


async def upload_pdf(store: Store, file: UploadFile, upload_limit: int) -> dict:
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
        return await run_in_threadpool(store.create, ingestion.new_document(filename, len(content)), content)
    finally:
        await file.close()


def extraction_response(store: Store, document_id: str, response: Response) -> dict:
    try:
        payload, _ = ingestion.extract_document(store, document_id)
    except ingestion.ParserUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    except ingestion.IngestionError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    response.headers["ETag"] = store.extraction_etag(payload)
    return payload


def include_patient_routes(application: FastAPI, accounts: Accounts, upload_limit: int, secure: bool) -> None:
    auth = APIRouter(prefix="/api/v1/auth")
    patient = APIRouter(prefix="/api/v1/patient")

    def json_credentials(request: Request) -> None:
        same_origin(request, secure=secure)
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise HTTPException(status_code=415, detail="Send credentials as JSON.")

    def active_session(request: Request) -> Session:
        session = accounts.session(request.cookies.get(SESSION_COOKIE))
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        return session

    def mutate(request: Request, session: Session = Depends(active_session)) -> Session:
        same_origin(request, secure=secure)
        token = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(token.encode("utf-8"), session.csrf_token.encode("ascii")):
            raise HTTPException(status_code=403, detail="The session verification token is invalid.")
        return session

    def read_workspace(session: Session = Depends(active_session)) -> Store:
        return accounts.workspace(session.user["id"])

    def write_workspace(session: Session = Depends(mutate)) -> Store:
        return accounts.workspace(session.user["id"])

    def throttle(request: Request) -> None:
        try:
            accounts.throttle(request.client.host if request.client else "unknown")
        except LoginThrottled:
            raise HTTPException(status_code=429, detail="Too many sign-in attempts. Try again shortly.",
                                headers={"Retry-After": str(LOGIN_WINDOW)}) from None

    def set_session(response: Response, session: Session) -> dict:
        response.set_cookie(SESSION_COOKIE, session.token, max_age=SESSION_TTL, path=COOKIE_PATH,
                            secure=secure, httponly=True, samesite="lax")
        return session.response()

    @auth.post("/signup", status_code=201, dependencies=[Depends(json_credentials)])
    def signup(payload: SignupPayload, request: Request, response: Response):
        throttle(request)
        try:
            session = accounts.signup(payload.username.lower(), payload.name, payload.password,
                                      request.cookies.get(SESSION_COOKIE))
        except UsernameTaken:
            raise HTTPException(status_code=409, detail="That username is already in use.") from None
        return set_session(response, session)

    @auth.post("/login", dependencies=[Depends(json_credentials)])
    def login(payload: LoginPayload, request: Request, response: Response):
        throttle(request)
        try:
            session = accounts.login(payload.username.lower(), payload.password, request.cookies.get(SESSION_COOKIE))
        except InvalidCredentials:
            raise HTTPException(status_code=401, detail="The username or password is incorrect.") from None
        return set_session(response, session)

    @auth.get("/session")
    def get_session(session: Session = Depends(active_session)):
        return session.response()

    @auth.post("/logout", status_code=204)
    def logout(session: Session = Depends(mutate)):
        accounts.logout(session)
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, path=COOKIE_PATH, secure=secure, httponly=True, samesite="lax")
        return response

    @patient.get("/documents")
    def documents(store: Store = Depends(read_workspace)):
        return {"documents": store.list()}

    @patient.post("/documents", status_code=201, response_model=Document)
    async def upload(file: UploadFile = File(...), store: Store = Depends(write_workspace)):
        return await upload_pdf(store, file, upload_limit)

    @patient.delete("/documents")
    def delete_documents(store: Store = Depends(write_workspace)) -> dict[str, int]:
        return {"documents_deleted": store.delete_documents()}

    @patient.get("/documents/{document_id}", response_model=Document)
    def document(document_id: UUID, store: Store = Depends(read_workspace)):
        return store.get(str(document_id))

    @patient.get("/documents/{document_id}/file")
    def document_file(document_id: UUID, download: bool = False, store: Store = Depends(read_workspace)):
        document = store.get(str(document_id))
        path = store.file_path(str(document_id))
        if not path.is_file():
            raise HTTPException(status_code=503, detail="The original document is unavailable.")
        return FileResponse(path, media_type="application/pdf", filename=document["filename"],
                            content_disposition_type="attachment" if download else "inline",
                            headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'"})

    @patient.delete("/documents/{document_id}", status_code=204)
    def delete_document(document_id: UUID, store: Store = Depends(write_workspace)):
        store.delete(str(document_id))
        return Response(status_code=204)

    @patient.post("/documents/{document_id}/extract", response_model=Extraction)
    def extract(document_id: UUID, response: Response, store: Store = Depends(write_workspace)):
        return extraction_response(store, str(document_id), response)

    @patient.get("/documents/{document_id}/extraction", response_model=Extraction)
    def get_extraction(document_id: UUID, response: Response, store: Store = Depends(read_workspace)):
        result = store.result(str(document_id), "extraction")
        if result is None:
            raise HTTPException(status_code=404, detail="Extraction is not available yet.")
        response.headers["ETag"] = store.extraction_etag(result)
        return result

    @patient.get("/documents/{document_id}/artifact")
    def get_artifact(document_id: UUID, store: Store = Depends(read_workspace)):
        result = store.result(str(document_id), "artifact")
        if result is None:
            raise HTTPException(status_code=404, detail="The full extraction artifact is not available yet.")
        return result

    @patient.delete("/extractions")
    def clear_extractions(store: Store = Depends(write_workspace)) -> dict[str, int]:
        return {"documents_reset": store.clear_extractions(clear_answers=True)}

    @patient.get("/profile")
    def get_profile(session: Session = Depends(active_session), store: Store = Depends(read_workspace)):
        return patient_views.profile_view(store, session.profile)

    @patient.patch("/profile")
    def edit_profile(payload: ProfilePatch, session: Session = Depends(mutate), store: Store = Depends(write_workspace)):
        profile = accounts.update_profile(session.user["id"], payload.model_dump(mode="json", exclude_unset=True))
        return patient_views.profile_view(store, profile)

    @patient.get("/dashboard")
    def get_dashboard(session: Session = Depends(active_session), store: Store = Depends(read_workspace)):
        return patient_views.dashboard_view(store, session.profile)

    @patient.put("/assessment/patients/{patient_key}/answers/{question_id}")
    def answer_question(patient_key: str, question_id: str, payload: AnswerRequest,
                        session: Session = Depends(mutate), store: Store = Depends(write_workspace)):
        generation = store.extraction_generation()
        dashboard = patient_views.dashboard_view(store, session.profile)
        if not any(question["id"] == question_id and question["patient_key"] == patient_key
                   for question in dashboard["questions"]):
            raise HTTPException(status_code=404, detail="The question is not available in this account.")
        answer = None if payload.answer == "unknown" else payload.answer
        store.save_answer(patient_key, question_id, answer, datetime.now(timezone.utc).isoformat(),
                          expected_generation=generation)
        return patient_views.dashboard_view(store, session.profile)

    application.include_router(auth)
    application.include_router(patient)
