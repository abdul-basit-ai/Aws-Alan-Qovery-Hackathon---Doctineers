import re
import secrets
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app import ingestion, patient_views
from app.accounts import Accounts, InvalidCredentials, LoginThrottled, LOGIN_WINDOW, SESSION_TTL, Session, UsernameTaken
from app.clinical_reviews import ClinicalReviews, anonymized_filename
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
    password: str = Field(min_length=4, max_length=128)
    role: Literal["patient", "doctor"] = "patient"


class ClinicalReviewPayload(PrivatePayload):
    decision: Literal["critical", "routine", "dismissed"]
    comment: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    evidence_version: str = Field(min_length=1, max_length=128)


class ReviewRequestPayload(PrivatePayload):
    evidence_version: str = Field(min_length=1, max_length=128)
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ReviewReplyPayload(PrivatePayload):
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    document_ids: list[UUID] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def require_reply_content(self):
        if not self.comment and not self.document_ids:
            raise ValueError("Enter a comment or choose a document to share.")
        return self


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


def pdf_response(store: Store, document_id: str, download: bool):
    document = store.get(document_id)
    path = store.file_path(document_id)
    if not path.is_file():
        raise HTTPException(status_code=503, detail="The original document is unavailable.")
    return FileResponse(path, media_type="application/pdf", filename=document["filename"],
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'"})


def include_patient_routes(application: FastAPI, accounts: Accounts, upload_limit: int, secure: bool) -> None:
    auth = APIRouter(prefix="/api/v1/auth")
    reviews = ClinicalReviews(accounts)

    def json_credentials(request: Request) -> None:
        same_origin(request, secure=secure)
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise HTTPException(status_code=415, detail="Send credentials as JSON.")

    def active_session(request: Request) -> Session:
        session = accounts.session(request.cookies.get(SESSION_COOKIE))
        if session is None:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        return session

    def require_patient(session: Session = Depends(active_session)) -> Session:
        if session.user["role"] != "patient":
            raise HTTPException(status_code=403, detail="This action requires a patient account.")
        return session

    def require_doctor(session: Session = Depends(active_session)) -> Session:
        if session.user["role"] != "doctor":
            raise HTTPException(status_code=403, detail="This action requires a doctor account.")
        return session

    patient = APIRouter(prefix="/api/v1/patient", dependencies=[Depends(require_patient)])
    doctor = APIRouter(prefix="/api/v1/doctor", dependencies=[Depends(require_doctor)])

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
                                      request.cookies.get(SESSION_COOKIE), role=payload.role)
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
    def delete_documents(session: Session = Depends(mutate), store: Store = Depends(write_workspace)) -> dict[str, int]:
        with reviews.remove_evidence(session.user["id"]):
            deleted = store.delete_documents()
        return {"documents_deleted": deleted}

    @patient.get("/documents/{document_id}", response_model=Document)
    def document(document_id: UUID, store: Store = Depends(read_workspace)):
        return store.get(str(document_id))

    @patient.get("/documents/{document_id}/file")
    def document_file(document_id: UUID, download: bool = False, store: Store = Depends(read_workspace)):
        return pdf_response(store, str(document_id), download)

    @patient.delete("/documents/{document_id}", status_code=204)
    def delete_document(document_id: UUID, session: Session = Depends(mutate), store: Store = Depends(write_workspace)):
        with reviews.remove_evidence(session.user["id"], str(document_id)):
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
    def clear_extractions(session: Session = Depends(mutate), store: Store = Depends(write_workspace)) -> dict[str, int]:
        with reviews.remove_evidence(session.user["id"]):
            reset = store.clear_extractions(clear_answers=True)
        return {"documents_reset": reset}

    @patient.get("/profile")
    def get_profile(session: Session = Depends(active_session), store: Store = Depends(read_workspace)):
        return patient_views.profile_view(store, session.profile)

    @patient.patch("/profile")
    def edit_profile(payload: ProfilePatch, session: Session = Depends(mutate), store: Store = Depends(write_workspace)):
        profile = accounts.update_profile(session.user["id"], payload.model_dump(mode="json", exclude_unset=True))
        return patient_views.profile_view(store, profile)

    @patient.get("/dashboard")
    def get_dashboard(session: Session = Depends(active_session), store: Store = Depends(read_workspace)):
        return reviews.patient_dashboard(session.user["id"], store)

    @patient.get("/review-requests")
    def review_requests(session: Session = Depends(active_session), store: Store = Depends(read_workspace)):
        return {"requests": reviews.patient_requests(session.user["id"], store)}

    @patient.post("/review-requests/{request_id}/replies", status_code=201)
    def reply_to_review(request_id: UUID, payload: ReviewReplyPayload, session: Session = Depends(mutate),
                        store: Store = Depends(write_workspace)):
        document_ids = list(dict.fromkeys(str(identifier) for identifier in payload.document_ids))
        return {"request": reviews.reply(session.user["id"], store, str(request_id), payload.comment, document_ids)}

    @patient.put("/assessment/patients/{patient_key}/answers/{question_id}")
    def answer_question(patient_key: str, question_id: str, payload: AnswerRequest,
                        session: Session = Depends(mutate), store: Store = Depends(write_workspace)):
        generation = store.extraction_generation()
        dashboard = patient_views.dashboard_view(store, session.profile)
        if not any(question["id"] == question_id and question["patient_key"] == patient_key
                   for question in dashboard["questions"]):
            raise HTTPException(status_code=404, detail="The question is not available in this account.")
        answer = None if payload.answer == "unknown" else payload.answer
        return reviews.answer(session.user["id"], store, patient_key, question_id, answer, generation)

    @doctor.get("/reviews")
    def review_inbox(session: Session = Depends(active_session)):
        return reviews.inbox(session.user["id"])

    @doctor.put("/patients/{patient_id}/reviews/{review_key}")
    def save_review(patient_id: UUID, review_key: str, payload: ClinicalReviewPayload, session: Session = Depends(mutate)):
        return {"review": reviews.save(session.user, str(patient_id), review_key,
                                       payload.evidence_version, payload.decision, payload.comment)}

    @doctor.post("/patients/{patient_id}/reviews/{review_key}/requests", status_code=201)
    def request_review_information(patient_id: UUID, review_key: str, payload: ReviewRequestPayload,
                                   session: Session = Depends(mutate)):
        return {"request": reviews.request_information(session.user, str(patient_id), review_key,
                                                      payload.evidence_version, payload.message)}

    @doctor.get("/patients/{patient_id}/reviews/{review_key}/documents.zip")
    def review_document_bundle(patient_id: UUID, review_key: str, evidence_version: Annotated[str, Query(min_length=1, max_length=128)],
                               session: Session = Depends(active_session)):
        content = reviews.evidence_bundle(session.user["id"], str(patient_id), review_key, evidence_version)
        return Response(content, media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="Supporting-reports.zip"', "Cache-Control": "no-store"})

    @doctor.get("/patients/{patient_id}/documents/{document_id}/file")
    def review_document_file(patient_id: UUID, document_id: UUID, download: bool = False,
                             session: Session = Depends(active_session)):
        content = reviews.evidence_pdf(session.user["id"], str(patient_id), str(document_id))
        disposition = "attachment" if download else "inline"
        return Response(content, media_type="application/pdf", headers={
            "Content-Disposition": f'{disposition}; filename="{anonymized_filename(str(document_id))}"',
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'", "Cache-Control": "no-store",
        })

    application.include_router(auth)
    application.include_router(patient)
    application.include_router(doctor)
