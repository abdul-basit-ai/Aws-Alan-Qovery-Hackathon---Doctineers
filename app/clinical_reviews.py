import hashlib
import io
import json
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app import anonymization, patient_views, review_followups


MAX_BUNDLE_BYTES = 64 * 1024 * 1024


def initialize(connection, workspace):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS patient_review_revisions ("
        "patient_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, revision TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_resolutions ("
        "patient_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "review_key TEXT NOT NULL, evidence_version TEXT NOT NULL, "
        "doctor_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, doctor_name TEXT NOT NULL, "
        "decision TEXT NOT NULL CHECK(decision IN ('critical','routine','dismissed')), "
        "comment TEXT NOT NULL, reviewed_at TEXT NOT NULL, generation INTEGER NOT NULL, recommendation TEXT NOT NULL, "
        "PRIMARY KEY(patient_id, review_key, evidence_version))"
    )
    connection.execute("CREATE INDEX IF NOT EXISTS review_resolutions_doctor ON review_resolutions(doctor_id, patient_id)")
    review_followups.initialize(connection)
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='doctor_assignments'").fetchone():
        _migrate_assigned_reviews(connection, workspace)


def revise(connection, patient_id):
    connection.execute("INSERT OR REPLACE INTO patient_review_revisions VALUES (?, ?)", (patient_id, uuid4().hex))


def _identity(row):
    return {"id": row["id"], "name": json.loads(row["profile"])["name"], "username": row["username"]}


def _hash(value):
    serialized = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _Snapshot:
    inputs: list
    saved_answers: dict
    documents: list
    generation: int

    def assessment_inputs(self):
        return self.inputs

    def answers(self):
        return self.saved_answers

    def list(self):
        return self.documents


@contextmanager
def _stable_workspace(store):
    with store.lock, store.connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        yield _Snapshot(store.assessment_inputs(), store.answers(), store.list(), store.extraction_generation())


def _review(row):
    return {
        "decision": row["decision"], "comment": row["comment"], "reviewed_at": row["reviewed_at"],
        "doctor": {"id": row["doctor_id"], "name": row["doctor_name"]},
    }


def _apply_review(item, review):
    item["clinical_review"] = review
    item["review_status"] = "reviewed"
    item.update(model_critical=item["critical"], model_status=item["status"], model_severity=item["severity"])
    match review["decision"]:
        case "critical":
            item.update(critical=True, severity="review")
        case "routine":
            item.update(critical=False, severity="routine")
        case "dismissed":
            item.update(critical=False, severity="dismissed", status="dismissed")


def _version_inputs(snapshot, profile):
    return {"records": snapshot.inputs, "profile": profile, "answer_state": sorted(snapshot.saved_answers.items()),
            "generation": snapshot.generation}


def _version_item(item):
    return {key: value for key, value in item.items() if key != "context_documents"}


def _resolution_cards(connection, patient_id, profile, snapshot):
    dashboard = patient_views.dashboard_view(snapshot, profile)
    revision = connection.execute("SELECT revision FROM patient_review_revisions WHERE patient_id=?", (patient_id,)).fetchone()
    version = _hash({**_version_inputs(snapshot, profile), "revision": revision["revision"] if revision else None})
    cases = review_followups.cases(connection, patient_id)
    for item in dashboard["recommendations"]:
        key = _hash((patient_id, item["patient_key"], item["id"]))
        case_revision = cases[key]["revision"] if key in cases else None
        model = _version_item(item)
        version_fields = (version, model, case_revision) if case_revision else (version, model)
        item.update(review_key=key, evidence_version=_hash(version_fields), clinical_review=None)
    return dashboard


def _insert_resolution(connection, patient_id, item, generation, review):
    return connection.execute(
        "INSERT INTO review_resolutions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(patient_id, review_key, evidence_version) DO NOTHING",
        (patient_id, item["review_key"], item["evidence_version"], review["doctor_id"], review["doctor_name"],
         review["decision"], review["comment"], review["reviewed_at"], generation, json.dumps(item, ensure_ascii=False)),
    ).rowcount


def _migrate_assigned_reviews(connection, workspace):
    rows = connection.execute(
        "SELECT previous.*, assignment.version AS assignment_version, assignment.doctor_id, "
        "patient.profile AS patient_profile, doctor.profile AS doctor_profile "
        "FROM clinical_reviews previous JOIN doctor_assignments assignment ON assignment.patient_id=previous.patient_id "
        "JOIN users patient ON patient.id=previous.patient_id JOIN users doctor ON doctor.id=assignment.doctor_id"
    ).fetchall()
    for row in rows:
        patient_id = row["patient_id"]
        profile = json.loads(row["patient_profile"])
        review = {**dict(row), "doctor_name": json.loads(row["doctor_profile"])["name"]}
        with _stable_workspace(workspace(patient_id)) as snapshot:
            legacy_version = _hash({**_version_inputs(snapshot, profile), "assignment": row["assignment_version"]})
            previous = patient_views.dashboard_view(snapshot, profile)
            matches = any(_hash((patient_id, item["patient_key"], item["id"])) == row["review_key"]
                          and _hash((legacy_version, _version_item(item))) == row["evidence_version"]
                          for item in previous["recommendations"])
            if matches:
                dashboard = _resolution_cards(connection, patient_id, profile, snapshot)
                item = next(item for item in dashboard["recommendations"] if item["review_key"] == row["review_key"])
            else:
                item = {
                    "id": row["review_key"], "review_key": row["review_key"], "evidence_version": row["evidence_version"],
                    "patient_name": profile["name"], "title": "Earlier clinical review",
                    "rationale": "The original source snapshot was not stored with this earlier review.",
                    "critical": True, "status": "action_recommended", "severity": "review", "review_status": "pending",
                    "criteria": [], "evidence": [], "sources": [], "confidence": None,
                }
            _insert_resolution(connection, patient_id, item, snapshot.generation, review)
    connection.execute("DROP TABLE clinical_reviews")
    connection.execute("DROP TABLE doctor_assignments")


def _source_ids(item):
    return {source["document_id"] for source in item["sources"]}


def _direct_document_ids(item):
    return _source_ids(item) | {
        evidence["document_id"] for criterion in item["criteria"]
        for evidence in criterion.get("evidence", []) if evidence.get("document_id")
    }


def _context_document_ids(item):
    return {document["document_id"] for document in item.get("context_documents", [])} | set(item.get("_retained_context_documents", []))


def _referenced_ids(item):
    return (_direct_document_ids(item) | _context_document_ids(item) |
            set(item.get("_followup_documents", [])) | set(item.get("_initial_documents", [])))


def _filenames(snapshot):
    return {document["id"]: document["filename"] for document in snapshot.documents}


def anonymized_filename(document_id):
    return f"Report-{document_id.replace('-', '')[:12]}.pdf"


def _profile_artifact(profile):
    patient = {}
    if profile.get("name"):
        patient["name"] = {"value": profile["name"]}
    if profile.get("date_of_birth"):
        patient["date_of_birth"] = {"value": profile["date_of_birth"], "iso_date": profile["date_of_birth"]}
    return {"patient": patient}


def _context(patient, snapshot, items=()):
    profile = {**json.loads(patient["profile"]), "username": patient["username"]}
    artifacts = [record["artifact"] for record in snapshot.inputs]
    for item in items:
        artifacts.append(_profile_artifact({"name": item.get("patient_name")}))
        if item.get("_privacy_profile"):
            artifacts.append(_profile_artifact(item["_privacy_profile"]))
    return anonymization.build_context(profile, artifacts)


def _doctor_payload(value, context, case_label, filenames):
    def neutralize(item):
        if isinstance(item, dict):
            result = {key: neutralize(field) for key, field in item.items()
                      if not key.startswith("_") and key not in {"date_of_birth", "username", "patient_key"}}
            if "patient_name" in result:
                result["patient_name"] = case_label
            if "filename" in result:
                identifier = item.get("document_id") or item.get("id")
                result["filename"] = anonymized_filename(identifier) if identifier in filenames else "Report.pdf"
            return result
        if isinstance(item, list):
            return [neutralize(element) for element in item]
        if isinstance(item, str):
            for identifier, filename in filenames.items():
                if filename in item:
                    item = item.replace(filename, anonymized_filename(identifier))
        return item

    result = anonymization.sanitize_payload(neutralize(value), context)
    if isinstance(value, dict) and "patient_name" in value:
        result["patient_name"] = case_label
    return result


def _doctor_identity(patient_id, profile):
    label = f"Case {_hash(patient_id)[:8].upper()}"
    return {"id": patient_id, "label": label, "name": label, "age": profile["age"], "sex": profile["sex"]}


def _shared_document_ids(requests):
    return {document["id"] for request in requests for reply in request["replies"] for document in reply["documents"]}


def _request_document_ids(requests, field):
    return {identifier for request in requests for identifier in request.get(field, [])}


def _case_document_ids(item, requests):
    return _referenced_ids(item) | _shared_document_ids(requests) | _request_document_ids(requests, "_source_documents")


def _anonymized_bytes(store, document_id, context):
    try:
        return anonymization.anonymize_pdf(store.file_path(document_id).read_bytes(), context)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Evidence document not found.") from None
    except anonymization.AnonymizationError:
        raise HTTPException(status_code=422, detail="This PDF requires manual anonymization before sharing.") from None


class ClinicalReviews:
    def __init__(self, accounts):
        self.accounts = accounts

    @staticmethod
    def _patient(connection, patient_id):
        patient = connection.execute(
            "SELECT id, username, profile FROM users WHERE id=? AND role='patient'", (patient_id,),
        ).fetchone()
        if patient is None:
            raise HTTPException(status_code=404, detail="Patient not found.")
        return patient

    @staticmethod
    def _dashboard(connection, patient, snapshot):
        patient_id = patient["id"]
        dashboard = _resolution_cards(connection, patient_id, json.loads(patient["profile"]), snapshot)
        saved = {(row["review_key"], row["evidence_version"]): row for row in connection.execute(
            "SELECT * FROM review_resolutions WHERE patient_id=? AND generation=?", (patient_id, snapshot.generation),
        )}
        for item in dashboard["recommendations"]:
            row = saved.get((item["review_key"], item["evidence_version"]))
            if row:
                _apply_review(item, _review(row))
        dashboard["summary"]["recommendations"] = sum(item["status"] != "dismissed" for item in dashboard["recommendations"])
        dashboard["summary"]["needs_review"] = sum(item["critical"] and item["review_status"] == "pending"
                                                  for item in dashboard["recommendations"])
        return dashboard

    def patient_dashboard(self, patient_id, store):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            with _stable_workspace(store) as snapshot:
                return self._dashboard(connection, patient, snapshot)

    @contextmanager
    def remove_evidence(self, patient_id, document_id=None):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield
            review_followups.remove_evidence(connection, patient_id, document_id)
            if document_id is None:
                connection.execute("DELETE FROM review_resolutions WHERE patient_id=?", (patient_id,))
            else:
                rows = connection.execute("SELECT * FROM review_resolutions WHERE patient_id=?", (patient_id,)).fetchall()
                for row in rows:
                    references = _referenced_ids(json.loads(row["recommendation"]))
                    if not references or document_id in references:
                        connection.execute("DELETE FROM review_resolutions WHERE patient_id=? AND review_key=? AND evidence_version=?",
                                           (patient_id, row["review_key"], row["evidence_version"]))
            revise(connection, patient_id)

    def answer(self, patient_id, store, patient_key, question_id, answer, generation):
        store.save_answer(patient_key, question_id, answer, datetime.now(timezone.utc).isoformat(),
                          expected_generation=generation)
        with self.accounts.connection() as connection:
            revise(connection, patient_id)
        return self.patient_dashboard(patient_id, store)

    @staticmethod
    def _history(connection, patient_id, doctor_id, snapshot):
        existing = _filenames(snapshot).keys()
        rows = connection.execute(
            "SELECT * FROM review_resolutions WHERE patient_id=? AND doctor_id=? AND generation=? ORDER BY reviewed_at DESC",
            (patient_id, doctor_id, snapshot.generation),
        )
        history = []
        for row in rows:
            item = json.loads(row["recommendation"])
            if _referenced_ids(item) <= existing:
                _apply_review(item, _review(row))
                if "_doctor_comment" in item:
                    item["clinical_review"]["comment"] = item["_doctor_comment"]
                history.append(item)
        return history

    def _workspace(self, patient_id):
        target = self.accounts.workspaces / patient_id / "mo.sqlite3"
        if target.is_file():
            return self.accounts.workspace(patient_id)
        return None

    def _visible_cases(self, connection, patient, snapshot, doctor_id):
        patient_id = patient["id"]
        files = _filenames(snapshot)
        dashboard = self._dashboard(connection, patient, snapshot)
        claims = review_followups.cases(connection, patient_id)
        visible = []
        for item in dashboard["recommendations"]:
            owner = review_followups.owner(claims.get(item["review_key"]), snapshot.generation)
            if item["clinical_review"] is None and (owner == doctor_id or (owner is None and item["critical"])):
                requests = review_followups.doctor_requests(connection, patient_id, snapshot.generation, item["review_key"], doctor_id, files)
                status = "pending"
                if requests:
                    status = "awaiting_patient" if any(row["status"] == "awaiting_patient" for row in requests) else "answered"
                visible.append((item, status, requests))
        for item in self._history(connection, patient_id, doctor_id, snapshot):
            requests = review_followups.doctor_requests(connection, patient_id, snapshot.generation, item["review_key"], doctor_id,
                                                        files, item["evidence_version"])
            visible.append((item, "resolved", requests))
        return dashboard["profile"], visible

    def inbox(self, doctor_id):
        pending, history = [], []
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patients = connection.execute(
                "SELECT id, username, profile FROM users WHERE role='patient' ORDER BY username"
            ).fetchall()
            for patient in patients:
                store = self._workspace(patient["id"])
                if store is None:
                    continue
                with _stable_workspace(store) as snapshot:
                    profile, visible = self._visible_cases(connection, patient, snapshot, doctor_id)
                    identity = _doctor_identity(patient["id"], profile)
                    files = _filenames(snapshot)
                    for item, status, requests in visible:
                        context = _context(patient, snapshot, [item])
                        documents = sorted(_case_document_ids(item, requests) & files.keys())
                        context_ids = (_context_document_ids(item) | _request_document_ids(requests, "_context_documents")) - _direct_document_ids(item)
                        entry = {"patient": identity, "recommendation": _doctor_payload(item, context, identity["label"], files),
                                 "is_history": status == "resolved", "case_status": status,
                                 "documents": [{"id": identifier, "filename": anonymized_filename(identifier),
                                                **({"context": True} if identifier in context_ids else {})} for identifier in documents],
                                 "followups": _doctor_payload(requests, context, identity["label"], files)}
                        (history if entry["is_history"] else pending).append(entry)
        history.sort(key=lambda entry: entry["recommendation"]["clinical_review"]["reviewed_at"], reverse=True)
        return {"reviews": pending + history, "summary": {"pending": len(pending), "reviewed": len(history)}}

    def _current_item(self, connection, patient, snapshot, doctor, review_key, expected_version):
        dashboard = self._dashboard(connection, patient, snapshot)
        item = next((item for item in dashboard["recommendations"] if item["review_key"] == review_key), None)
        if item is None:
            raise HTTPException(status_code=404, detail="Recommendation no longer available.")
        if item["evidence_version"] != expected_version:
            raise HTTPException(status_code=409, detail="Supporting information changed. Refresh the review before saving.")
        if item["clinical_review"] is not None:
            raise HTTPException(status_code=409, detail="This review has already been resolved.")
        claim = review_followups.cases(connection, patient["id"]).get(review_key)
        owner = review_followups.owner(claim, snapshot.generation)
        if owner is not None and owner != doctor["id"]:
            raise HTTPException(status_code=409, detail="Another doctor is following this case. Refresh your inbox.")
        if not item["critical"] and owner is None:
            raise HTTPException(status_code=404, detail="Recommendation no longer available.")
        return item, dashboard["profile"]

    def save(self, doctor, patient_id, review_key, expected_version, decision, comment):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Recommendation no longer available.")
            with _stable_workspace(store) as snapshot:
                item, profile = self._current_item(connection, patient, snapshot, doctor, review_key, expected_version)
                context = _context(patient, snapshot, [item])
                files = _filenames(snapshot)
                requests = review_followups.doctor_requests(connection, patient_id, snapshot.generation, review_key, doctor["id"], files)
                label = _doctor_identity(patient_id, profile)["label"]
                safe_comment = _doctor_payload(comment, context, label, files)
                item.update(_followup_documents=sorted(_shared_document_ids(requests)), _doctor_comment=safe_comment,
                            _initial_documents=sorted(_request_document_ids(requests, "_source_documents")),
                            _retained_context_documents=sorted(_request_document_ids(requests, "_context_documents")),
                            _privacy_profile=json.loads(patient["profile"]))
                review = {"doctor_id": doctor["id"], "doctor_name": doctor["name"], "decision": decision, "comment": comment,
                          "reviewed_at": datetime.now(timezone.utc).isoformat()}
                if not _insert_resolution(connection, patient_id, item, snapshot.generation, review):
                    raise HTTPException(status_code=409, detail="This review has already been resolved.")
                review_followups.close(connection, patient_id, review_key, expected_version)
                connection.commit()
        return _doctor_payload(_review({**review, "comment": safe_comment}), context, label, files)

    def request_information(self, doctor, patient_id, review_key, expected_version, message):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Recommendation no longer available.")
            with _stable_workspace(store) as snapshot:
                item, profile = self._current_item(connection, patient, snapshot, doctor, review_key, expected_version)
                files = _filenames(snapshot)
                context = _context(patient, snapshot, [item])
                label = _doctor_identity(patient_id, profile)["label"]
                safe_message = _doctor_payload(message, context, label, files)
                request = review_followups.create_request(connection, patient_id, snapshot.generation, review_key,
                                                          doctor, message, safe_message, _referenced_ids(item) & files.keys(),
                                                          _context_document_ids(item) & files.keys())
                result = review_followups.request_view(connection, request, files, doctor_side=True)
                return _doctor_payload(result, context, label, files)

    def patient_requests(self, patient_id, store):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            with _stable_workspace(store) as snapshot:
                return review_followups.patient_requests(connection, patient_id, snapshot.generation, _filenames(snapshot))

    def reply(self, patient_id, store, request_id, comment, document_ids):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            with _stable_workspace(store) as snapshot:
                files = _filenames(snapshot)
                request = review_followups.patient_request(connection, patient_id, request_id, snapshot.generation)
                if request is None or not set(json.loads(request["source_documents"])) <= files.keys():
                    raise HTTPException(status_code=404, detail="Review request not found.")
                if request["status"] == "closed":
                    raise HTTPException(status_code=409, detail="This review request is closed.")
                if not set(document_ids) <= files.keys():
                    raise HTTPException(status_code=404, detail="A selected document was not found in your library.")
                context = _context(patient, snapshot)
                for identifier in document_ids:
                    _anonymized_bytes(store, identifier, context)
                label = f"Case {_hash(patient_id)[:8].upper()}"
                safe_comment = _doctor_payload(comment, context, label, files)
                reply = review_followups.add_reply(connection, request, comment, safe_comment, document_ids)
                return review_followups.request_view(connection, reply, files)

    def evidence_pdf(self, doctor_id, patient_id, document_id):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Evidence document not found.")
            with _stable_workspace(store) as snapshot:
                _, visible = self._visible_cases(connection, patient, snapshot, doctor_id)
                allowed = [item for item, _, requests in visible if document_id in _case_document_ids(item, requests)]
                if not allowed or document_id not in _filenames(snapshot):
                    raise HTTPException(status_code=404, detail="Evidence document not found.")
                return _anonymized_bytes(store, document_id, _context(patient, snapshot, allowed))

    def evidence_bundle(self, doctor_id, patient_id, review_key, evidence_version):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Review evidence bundle not found.")
            with _stable_workspace(store) as snapshot:
                _, visible = self._visible_cases(connection, patient, snapshot, doctor_id)
                match = next(((item, requests) for item, _, requests in visible if item["review_key"] == review_key
                              and item["evidence_version"] == evidence_version), None)
                if match is None:
                    raise HTTPException(status_code=404, detail="Review evidence bundle not found.")
                item, requests = match
                documents = {document["id"]: document for document in snapshot.documents}
                identifiers = sorted(_case_document_ids(item, requests) & documents.keys())
                limit_message = "This bundle is too large. Open the anonymized PDFs individually."
                if sum(documents[identifier]["size_bytes"] for identifier in identifiers) > MAX_BUNDLE_BYTES:
                    raise HTTPException(status_code=413, detail=limit_message)
                context = _context(patient, snapshot, [item])
                output = io.BytesIO()
                with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    for identifier in identifiers:
                        archive.writestr(anonymized_filename(identifier), _anonymized_bytes(store, identifier, context))
                        if output.tell() > MAX_BUNDLE_BYTES:
                            raise HTTPException(status_code=413, detail=limit_message)
                return output.getvalue()
