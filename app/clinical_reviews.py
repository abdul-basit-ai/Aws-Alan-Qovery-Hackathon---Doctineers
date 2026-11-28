import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from app import patient_views


def initialize(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS doctor_assignments ("
        "patient_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, "
        "doctor_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, version TEXT NOT NULL)"
    )
    connection.execute("CREATE INDEX IF NOT EXISTS doctor_assignments_doctor ON doctor_assignments(doctor_id)")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS clinical_reviews ("
        "patient_id TEXT NOT NULL REFERENCES doctor_assignments(patient_id) ON DELETE CASCADE, "
        "review_key TEXT NOT NULL, evidence_version TEXT NOT NULL, "
        "decision TEXT NOT NULL CHECK(decision IN ('critical','routine','dismissed')), "
        "comment TEXT NOT NULL, reviewed_at TEXT NOT NULL, PRIMARY KEY(patient_id, review_key))"
    )


def invalidate(connection, patient_id):
    connection.execute("UPDATE doctor_assignments SET version=? WHERE patient_id=?", (uuid4().hex, patient_id))
    connection.execute("DELETE FROM clinical_reviews WHERE patient_id=?", (patient_id,))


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


def _review(row, doctor):
    return {
        "decision": row["decision"], "comment": row["comment"], "reviewed_at": row["reviewed_at"],
        "doctor": {"id": doctor["id"], "name": doctor["name"]},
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


class ClinicalReviews:
    def __init__(self, accounts):
        self.accounts = accounts

    def doctors(self):
        with self.accounts.connection() as connection:
            return [_identity(row) for row in connection.execute(
                "SELECT id, username, profile FROM users WHERE role='doctor' ORDER BY username"
            )]

    @staticmethod
    def _assignment(connection, patient_id):
        return connection.execute(
            "SELECT doctor.id, doctor.username, doctor.profile, a.version FROM doctor_assignments a "
            "JOIN users doctor ON doctor.id=a.doctor_id WHERE a.patient_id=? AND doctor.role='doctor'", (patient_id,)
        ).fetchone()

    def care_team(self, patient_id):
        with self.accounts.connection() as connection:
            doctor = self._assignment(connection, patient_id)
            return {"doctor": _identity(doctor) if doctor else None}

    def assign(self, patient_id, doctor_id):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = self._assignment(connection, patient_id)
            if current and current["id"] == doctor_id:
                return {"doctor": _identity(current)}
            doctor = None
            if doctor_id is not None:
                doctor = connection.execute(
                    "SELECT id, username, profile FROM users WHERE id=? AND role='doctor'", (doctor_id,)
                ).fetchone()
                if doctor is None:
                    raise HTTPException(status_code=404, detail="Doctor not found.")
            connection.execute("DELETE FROM doctor_assignments WHERE patient_id=?", (patient_id,))
            if doctor:
                connection.execute("INSERT INTO doctor_assignments VALUES (?, ?, ?)",
                                   (patient_id, doctor_id, uuid4().hex))
            return {"doctor": _identity(doctor) if doctor else None}

    @staticmethod
    def _assigned_patient(connection, doctor_id, patient_id):
        patient = connection.execute(
            "SELECT patient.id, patient.username, patient.profile FROM doctor_assignments a "
            "JOIN users patient ON patient.id=a.patient_id WHERE a.patient_id=? AND a.doctor_id=? AND patient.role='patient'",
            (patient_id, doctor_id),
        ).fetchone()
        if patient is None:
            raise HTTPException(status_code=404, detail="Assigned patient not found.")
        return patient

    def _dashboard(self, connection, patient, snapshot):
        patient_id = patient["id"]
        profile = json.loads(patient["profile"])
        dashboard = patient_views.dashboard_view(snapshot, profile)
        assignment = self._assignment(connection, patient_id)
        doctor = _identity(assignment) if assignment else None
        dashboard["care_team"] = {"doctor": doctor}
        saved = {row["review_key"]: row for row in connection.execute(
            "SELECT * FROM clinical_reviews WHERE patient_id=?", (patient_id,)
        )} if doctor else {}
        version = _hash({
            "records": snapshot.inputs, "profile": profile, "answer_state": sorted(snapshot.saved_answers.items()),
            "generation": snapshot.generation, "assignment": assignment["version"] if assignment else None,
        })
        for item in dashboard["recommendations"]:
            key = _hash((patient_id, item["patient_key"], item["id"]))
            item.update(review_key=key, evidence_version=_hash((version, item)), clinical_review=None)
            row = saved.get(key)
            if row and row["evidence_version"] == item["evidence_version"]:
                _apply_review(item, _review(row, doctor))
        dashboard["summary"]["recommendations"] = sum(item["status"] != "dismissed" for item in dashboard["recommendations"])
        dashboard["summary"]["needs_review"] = sum(item["critical"] and item["review_status"] == "pending"
                                                  for item in dashboard["recommendations"])
        return dashboard

    def patient_dashboard(self, patient_id, store):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = connection.execute("SELECT id, profile FROM users WHERE id=?", (patient_id,)).fetchone()
            with _stable_workspace(store) as snapshot:
                return self._dashboard(connection, patient, snapshot)

    def invalidate_patient(self, patient_id):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            invalidate(connection, patient_id)

    def answer(self, patient_id, store, patient_key, question_id, answer, generation):
        store.save_answer(patient_key, question_id, answer, datetime.now(timezone.utc).isoformat(),
                          expected_generation=generation)
        self.invalidate_patient(patient_id)
        return self.patient_dashboard(patient_id, store)

    def inbox(self, doctor_id):
        reviews = []
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patients = connection.execute(
                "SELECT patient.id, patient.username, patient.profile FROM doctor_assignments a "
                "JOIN users patient ON patient.id=a.patient_id WHERE a.doctor_id=? AND patient.role='patient' ORDER BY patient.username",
                (doctor_id,),
            ).fetchall()
            for patient in patients:
                store = self.accounts.workspace(patient["id"])
                with _stable_workspace(store) as snapshot:
                    dashboard = self._dashboard(connection, patient, snapshot)
                reviews.extend({"patient": _identity(patient), "recommendation": item} for item in _critical_items(dashboard))
        reviewed = sum(item["recommendation"]["clinical_review"] is not None for item in reviews)
        return {"reviews": reviews, "summary": {"pending": len(reviews) - reviewed, "reviewed": reviewed}}

    def save(self, doctor_id, patient_id, review_key, expected_version, decision, comment):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._assigned_patient(connection, doctor_id, patient_id)
            store = self.accounts.workspace(patient_id)
            with _stable_workspace(store) as snapshot:
                dashboard = self._dashboard(connection, patient, snapshot)
                item = next((item for item in _critical_items(dashboard) if item["review_key"] == review_key), None)
                if item is None:
                    raise HTTPException(status_code=404, detail="Recommendation no longer available.")
                if item["evidence_version"] != expected_version:
                    raise HTTPException(status_code=409, detail="Supporting information changed. Refresh the review before saving.")
                reviewed_at = datetime.now(timezone.utc).isoformat()
                connection.execute(
                    "INSERT OR REPLACE INTO clinical_reviews VALUES (?, ?, ?, ?, ?, ?)",
                    (patient_id, review_key, expected_version, decision, comment, reviewed_at),
                )
                connection.commit()
        return _review({"decision": decision, "comment": comment, "reviewed_at": reviewed_at}, dashboard["care_team"]["doctor"])

    def evidence_store(self, doctor_id, patient_id, document_id):
        with self.accounts.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            patient = self._assigned_patient(connection, doctor_id, patient_id)
            store = self.accounts.workspace(patient_id)
            with _stable_workspace(store) as snapshot:
                dashboard = self._dashboard(connection, patient, snapshot)
                if not any(source["document_id"] == document_id for item in _critical_items(dashboard) for source in item["sources"]):
                    raise HTTPException(status_code=404, detail="Evidence document not found.")
            return store
