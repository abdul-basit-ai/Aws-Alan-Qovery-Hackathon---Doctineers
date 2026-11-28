import json
from datetime import datetime, timezone
from uuid import uuid4


def initialize(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_cases ("
        "patient_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, review_key TEXT NOT NULL, "
        "doctor_id TEXT REFERENCES users(id) ON DELETE SET NULL, owner_generation INTEGER, revision TEXT, PRIMARY KEY(patient_id, review_key))"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_requests ("
        "id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, review_key TEXT NOT NULL, "
        "doctor_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, doctor_name TEXT NOT NULL, "
        "message TEXT NOT NULL, doctor_message TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('awaiting_patient','answered','closed')), "
        "created_at TEXT NOT NULL, generation INTEGER NOT NULL, source_documents TEXT NOT NULL, resolution_version TEXT)"
    )
    connection.execute("CREATE INDEX IF NOT EXISTS review_requests_case ON review_requests(patient_id, review_key, generation)")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_replies ("
        "id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES review_requests(id) ON DELETE CASCADE, "
        "comment TEXT NOT NULL, doctor_comment TEXT NOT NULL, document_ids TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS review_request_context ("
        "request_id TEXT PRIMARY KEY REFERENCES review_requests(id) ON DELETE CASCADE, documents TEXT NOT NULL)"
    )


def cases(connection, patient_id):
    return {row["review_key"]: row for row in connection.execute("SELECT * FROM review_cases WHERE patient_id=?", (patient_id,))}


def owner(case, generation):
    return case["doctor_id"] if case and case["owner_generation"] == generation else None


def _replies(connection, request_id):
    return connection.execute("SELECT * FROM review_replies WHERE request_id=? ORDER BY created_at, id", (request_id,)).fetchall()


def request_view(connection, row, filenames, *, doctor_side=False):
    replies = [
        {"id": reply["id"], "comment": reply["doctor_comment" if doctor_side else "comment"], "created_at": reply["created_at"],
         "documents": [{"id": identifier, "filename": filenames[identifier]}
                       for identifier in json.loads(reply["document_ids"]) if identifier in filenames]}
        for reply in _replies(connection, row["id"])
    ]
    request = {
        "id": row["id"], "review_key": row["review_key"], "doctor": {"id": row["doctor_id"], "name": row["doctor_name"]},
        "message": row["doctor_message" if doctor_side else "message"], "status": row["status"],
        "created_at": row["created_at"], "replies": replies,
    }
    if doctor_side:
        context = connection.execute("SELECT documents FROM review_request_context WHERE request_id=?", (row["id"],)).fetchone()
        request["_source_documents"] = json.loads(row["source_documents"])
        request["_context_documents"] = json.loads(context["documents"]) if context else []
    return request


def patient_requests(connection, patient_id, generation, filenames):
    rows = connection.execute(
        "SELECT * FROM review_requests WHERE patient_id=? AND generation=? ORDER BY created_at DESC, id",
        (patient_id, generation),
    )
    return [request_view(connection, row, filenames) for row in rows if set(json.loads(row["source_documents"])) <= filenames.keys()]


def doctor_requests(connection, patient_id, generation, review_key, doctor_id, filenames, resolution_version=None):
    rows = connection.execute(
        "SELECT * FROM review_requests WHERE patient_id=? AND generation=? AND review_key=? AND doctor_id=? "
        "AND resolution_version IS ? ORDER BY created_at DESC, id",
        (patient_id, generation, review_key, doctor_id, resolution_version),
    )
    return [request_view(connection, row, filenames, doctor_side=True) for row in rows
            if set(json.loads(row["source_documents"])) <= filenames.keys()]


def create_request(connection, patient_id, generation, review_key, doctor, message, doctor_message, sources, context_sources):
    connection.execute(
        "INSERT INTO review_cases (patient_id, review_key, doctor_id, owner_generation) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(patient_id, review_key) DO UPDATE SET doctor_id=excluded.doctor_id, owner_generation=excluded.owner_generation",
        (patient_id, review_key, doctor["id"], generation),
    )
    identifier = str(uuid4())
    connection.execute(
        "INSERT INTO review_requests VALUES (?, ?, ?, ?, ?, ?, ?, 'awaiting_patient', ?, ?, ?, NULL)",
        (identifier, patient_id, review_key, doctor["id"], doctor["name"], message, doctor_message,
         datetime.now(timezone.utc).isoformat(), generation, json.dumps(sorted(sources))),
    )
    if context_sources:
        connection.execute("INSERT INTO review_request_context VALUES (?, ?)", (identifier, json.dumps(sorted(context_sources))))
    return connection.execute("SELECT * FROM review_requests WHERE id=?", (identifier,)).fetchone()


def patient_request(connection, patient_id, request_id, generation):
    return connection.execute(
        "SELECT * FROM review_requests WHERE id=? AND patient_id=? AND generation=?", (request_id, patient_id, generation),
    ).fetchone()


def add_reply(connection, request, comment, doctor_comment, document_ids):
    identifier = str(uuid4())
    connection.execute("INSERT INTO review_replies VALUES (?, ?, ?, ?, ?, ?)",
                       (identifier, request["id"], comment, doctor_comment, json.dumps(document_ids), datetime.now(timezone.utc).isoformat()))
    connection.execute("UPDATE review_requests SET status='answered' WHERE id=?", (request["id"],))
    connection.execute("UPDATE review_cases SET revision=? WHERE patient_id=? AND review_key=?",
                       (identifier, request["patient_id"], request["review_key"]))
    return connection.execute("SELECT * FROM review_requests WHERE id=?", (request["id"],)).fetchone()


def close(connection, patient_id, review_key, evidence_version):
    connection.execute(
        "UPDATE review_requests SET status='closed', resolution_version=? "
        "WHERE patient_id=? AND review_key=? AND status<>'closed'", (evidence_version, patient_id, review_key),
    )
    connection.execute("UPDATE review_cases SET doctor_id=NULL,owner_generation=NULL WHERE patient_id=? AND review_key=?", (patient_id, review_key))


def remove_evidence(connection, patient_id, document_id):
    if document_id is None:
        connection.execute("DELETE FROM review_requests WHERE patient_id=?", (patient_id,))
        connection.execute("DELETE FROM review_cases WHERE patient_id=?", (patient_id,))
        return
    rows = connection.execute("SELECT * FROM review_requests WHERE patient_id=?", (patient_id,)).fetchall()
    for row in rows:
        documents = set(json.loads(row["source_documents"]))
        for reply in _replies(connection, row["id"]):
            documents.update(json.loads(reply["document_ids"]))
        if document_id in documents:
            connection.execute("DELETE FROM review_requests WHERE id=?", (row["id"],))
    connection.execute(
        "UPDATE review_cases SET doctor_id=NULL,owner_generation=NULL WHERE patient_id=? AND NOT EXISTS ("
        "SELECT 1 FROM review_requests WHERE review_requests.patient_id=review_cases.patient_id "
        "AND review_requests.review_key=review_cases.review_key AND review_requests.status<>'closed')", (patient_id,),
    )
