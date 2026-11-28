import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app import patient_views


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
        case "routine":
            item.update(critical=False, severity="routine")
        case "dismissed":
            item.update(critical=False, severity="dismissed", status="dismissed")


def _critical_items(dashboard):
    return [item for item in dashboard["recommendations"] if item.get("model_critical", item["critical"])]


def _version_inputs(snapshot, profile):
    return {"records": snapshot.inputs, "profile": profile, "answer_state": sorted(snapshot.saved_answers.items()),
            "generation": snapshot.generation}


def _resolution_cards(connection, patient_id, profile, snapshot):
    dashboard = patient_views.dashboard_view(snapshot, profile)
    revision = connection.execute("SELECT revision FROM patient_review_revisions WHERE patient_id=?", (patient_id,)).fetchone()
    version = _hash({**_version_inputs(snapshot, profile), "revision": revision["revision"] if revision else None})
    for item in dashboard["recommendations"]:
        item.update(review_key=_hash((patient_id, item["patient_key"], item["id"])),
                    evidence_version=_hash((version, item)), clinical_review=None)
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
                          and _hash((legacy_version, item)) == row["evidence_version"]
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


def _referenced_ids(item):
    return _source_ids(item) | {evidence["document_id"] for criterion in item["criteria"]
                                for evidence in criterion.get("evidence", []) if evidence.get("document_id")}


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
        existing = {record["id"] for record in snapshot.inputs}
        rows = connection.execute(
            "SELECT * FROM review_resolutions WHERE patient_id=? AND doctor_id=? AND generation=? ORDER BY reviewed_at DESC",
            (patient_id, doctor_id, snapshot.generation),
        )
        history = []
        for row in rows:
            item = json.loads(row["recommendation"])
            if _referenced_ids(item) <= existing:
                _apply_review(item, _review(row))
                history.append(item)
        return history

    def _workspace(self, patient_id):
        target = self.accounts.workspaces / patient_id / "mo.sqlite3"
        if target.is_file():
            return self.accounts.workspace(patient_id)
        return None

    def inbox(self, doctor_id):
        pending = []
        history = []
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patients = connection.execute(
                "SELECT id, username, profile FROM users WHERE role='patient' ORDER BY username"
            ).fetchall()
            for patient in patients:
                store = self._workspace(patient["id"])
                if store is None:
                    continue
                identity = _identity(patient)
                with _stable_workspace(store) as snapshot:
                    dashboard = self._dashboard(connection, patient, snapshot)
                    pending.extend({"patient": identity, "recommendation": item, "is_history": False}
                                   for item in _critical_items(dashboard) if item["clinical_review"] is None)
                    history.extend({"patient": identity, "recommendation": item, "is_history": True}
                                   for item in self._history(connection, patient["id"], doctor_id, snapshot))
        history.sort(key=lambda entry: entry["recommendation"]["clinical_review"]["reviewed_at"], reverse=True)
        return {"reviews": pending + history, "summary": {"pending": len(pending), "reviewed": len(history)}}

    def save(self, doctor, patient_id, review_key, expected_version, decision, comment):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Recommendation no longer available.")
            with _stable_workspace(store) as snapshot:
                dashboard = self._dashboard(connection, patient, snapshot)
                item = next((item for item in dashboard["recommendations"] if item["review_key"] == review_key), None)
                if item is None:
                    raise HTTPException(status_code=404, detail="Recommendation no longer available.")
                if item["evidence_version"] != expected_version:
                    raise HTTPException(status_code=409, detail="Supporting information changed. Refresh the review before saving.")
                if item["clinical_review"] is not None:
                    raise HTTPException(status_code=409, detail="This review has already been resolved.")
                if not item["critical"]:
                    raise HTTPException(status_code=404, detail="Recommendation no longer available.")
                review = {"doctor_id": doctor["id"], "doctor_name": doctor["name"], "decision": decision, "comment": comment,
                          "reviewed_at": datetime.now(timezone.utc).isoformat()}
                if not _insert_resolution(connection, patient_id, item, snapshot.generation, review):
                    raise HTTPException(status_code=409, detail="This review has already been resolved.")
                connection.commit()
        return _review(review)

    def evidence_store(self, doctor_id, patient_id, document_id):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._patient(connection, patient_id)
            store = self._workspace(patient_id)
            if store is None:
                raise HTTPException(status_code=404, detail="Evidence document not found.")
            with _stable_workspace(store) as snapshot:
                dashboard = self._dashboard(connection, patient, snapshot)
                available = [item for item in _critical_items(dashboard) if item["clinical_review"] is None]
                available.extend(self._history(connection, patient_id, doctor_id, snapshot))
                if not any(document_id in _source_ids(item) for item in available):
                    raise HTTPException(status_code=404, detail="Evidence document not found.")
            return store
