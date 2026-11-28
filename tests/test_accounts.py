import hashlib
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.patient_api import SESSION_COOKIE
from app.storage import Store

if __package__:
    from .test_prevention import lab_pdf
else:
    from test_prevention import lab_pdf


PASSWORD = " pass with spaces  "
PROFILE = "/api/v1/patient/profile"
DOCUMENTS = "/api/v1/patient/documents"
SESSION = "/api/v1/auth/session"
SIGNUP = "/api/v1/auth/signup"
LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"


class AccountTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "APP_ENV": "development", "APP_API_TOKEN": "worker-demo-only", "DATA_DIR": directory,
            "MAX_UPLOAD_MB": "3",
        }))
        self.app = create_app()
        self.client = self.enterContext(TestClient(self.app))

    def signup(self, client=None, username="example.one", name="Example Name"):
        client = client or self.client
        response = client.post(SIGNUP, json={"username": username, "name": name, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        return response

    def upload(self, client, csrf, content):
        response = client.post(DOCUMENTS, headers={"X-CSRF-Token": csrf},
                               files={"file": ("report.pdf", content, "application/pdf")})
        self.assertEqual(response.status_code, 201, response.text)
        return f"{DOCUMENTS}/{response.json()['id']}"

    def test_signup_hashes_credentials_and_login_rotates_and_revokes_sessions(self):
        self.assertEqual(self.client.get(SESSION).status_code, 401)
        self.assertEqual(self.client.get(DOCUMENTS).status_code, 401)
        signup = self.signup(username="Example.One")
        data = signup.json()
        self.assertEqual(data["user"]["username"], "example.one")
        self.assertEqual(data["user"]["name"], "Example Name")
        first = self.client.cookies[SESSION_COOKIE]
        self.assertNotIn(first, signup.text)
        cookie = signup.headers["set-cookie"]
        for option in ("HttpOnly", "SameSite=lax", "Max-Age=86400", "Path=/api/v1"):
            self.assertIn(option, cookie)
        self.assertEqual(self.client.get(SESSION).json(), data)
        with self.app.state.accounts.connection() as connection:
            row = connection.execute("SELECT * FROM users").fetchone()
            self.assertEqual(row["password_iterations"], 600_000)
            self.assertEqual(len(row["salt"]), 16)
            self.assertEqual(row["password_hash"], hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), row["salt"], 600_000))
            stored = connection.execute("SELECT token_hash FROM sessions").fetchone()[0]
        self.assertEqual(stored, hashlib.sha256(first.encode()).digest())
        with TestClient(create_app()) as restarted:
            session = restarted.get(SESSION, headers={"Cookie": f"{SESSION_COOKIE}={first}"})
            self.assertEqual(session.json(), data)
        duplicate = self.client.post(SIGNUP, json={"username": "EXAMPLE.ONe", "name": "Another", "password": PASSWORD})
        self.assertEqual(duplicate.status_code, 409)
        wrong = self.client.post(LOGIN, json={"username": "example.one", "password": PASSWORD.strip()})
        self.assertEqual(wrong.status_code, 401)
        login = self.client.post(LOGIN, json={"username": "EXAMPLE.one", "password": PASSWORD})
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(login.json()["user"], data["user"])
        second = self.client.cookies[SESSION_COOKIE]
        self.assertNotEqual(first, second)
        with TestClient(self.app) as separate:
            self.assertEqual(separate.get(SESSION, headers={"Cookie": f"{SESSION_COOKIE}={first}"}).status_code, 401)
        self.assertEqual(self.client.post(LOGOUT, headers={"X-CSRF-Token": data["csrf_token"]}).status_code, 403)
        logout = self.client.post(LOGOUT, headers={"X-CSRF-Token": login.json()["csrf_token"]})
        self.assertEqual(logout.status_code, 204, logout.text)
        self.assertIn("Max-Age=0", logout.headers["set-cookie"])
        self.assertEqual(self.client.get(SESSION, headers={"Cookie": f"{SESSION_COOKIE}={second}"}).status_code, 401)

    def test_four_character_password_signup_and_login(self):
        payload = {"username": "short.password", "name": "Example Name", "password": "abc"}
        self.assertEqual(self.client.post(SIGNUP, json=payload).status_code, 422)
        payload["password"] = "x" * 129
        self.assertEqual(self.client.post(SIGNUP, json=payload).status_code, 422)
        payload["password"] = "demo"
        signup = self.client.post(SIGNUP, json=payload)
        self.assertEqual(signup.status_code, 201, signup.text)
        self.assertEqual(self.client.post(LOGOUT, headers={"X-CSRF-Token": signup.json()["csrf_token"]}).status_code, 204)
        login = self.client.post(LOGIN, json={"username": payload["username"], "password": "demo"})
        self.assertEqual(login.status_code, 200, login.text)

    def test_expired_sessions_and_repeated_failed_logins_are_bounded(self):
        self.signup()
        with self.app.state.accounts.connection() as connection:
            connection.execute("UPDATE sessions SET expires_at=0")
        self.assertEqual(self.client.get(SESSION).status_code, 401)
        self.assertEqual(self.client.get(PROFILE).status_code, 401)
        with patch("app.accounts.LOGIN_LIMIT", 2):
            failed = self.client.post(LOGIN, json={"username": "missing", "password": PASSWORD})
            self.assertEqual(failed.status_code, 401)
            limited = self.client.post(LOGIN, json={"username": "different", "password": PASSWORD})
            self.assertEqual(limited.status_code, 429)
            self.assertEqual(limited.headers["retry-after"], "60")

    def test_mutations_require_json_auth_origin_and_current_csrf(self):
        form = {"username": "example.one", "password": PASSWORD, "name": "Example Name"}
        self.assertEqual(self.client.post(SIGNUP, data=form).status_code, 415)
        foreign = self.client.post(SIGNUP, json=form, headers={"Origin": "http://another.example"})
        self.assertEqual(foreign.status_code, 403)
        signup = self.client.post(SIGNUP, json=form, headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(signup.status_code, 201)
        self.assertEqual(self.client.patch(PROFILE, json={"name": "Changed"}).status_code, 403)
        csrf = {"X-CSRF-Token": signup.json()["csrf_token"]}
        self.assertEqual(self.client.patch(PROFILE, json={"name": "Changed"},
                                           headers={**csrf, "Origin": "http://another.example"}).status_code, 403)
        profile = self.client.patch(PROFILE, headers=csrf, json={
            "name": "  Example Renamed  ", "age": 46, "sex": "other", "date_of_birth": "1980-03-12",
        })
        self.assertEqual(profile.status_code, 200, profile.text)
        self.assertEqual(profile.json()["name"], "Example Renamed")
        self.assertEqual(profile.json()["field_sources"], {"name": "manual", "age": "manual", "sex": "manual", "date_of_birth": "manual"})
        self.assertEqual(self.client.get(PROFILE).json(), profile.json())
        self.assertEqual(self.client.get(SESSION).json()["user"]["name"], "Example Renamed")
        for invalid in ({"age": 121}, {"age": "46"}, {"date_of_birth": "2099-01-01"}, {"date_of_birth": "2024-02-30"}):
            self.assertEqual(self.client.patch(PROFILE, headers=csrf, json=invalid).status_code, 422)
        self.assertEqual(self.client.get(PROFILE).json(), profile.json())

    def test_production_origin_and_secure_cookie_work_behind_tls_termination(self):
        with patch.dict(os.environ, {"APP_ENV": "production"}):
            production = create_app()
        with TestClient(production, base_url="http://mo.example") as proxy:
            payload = {"username": "proxy-user", "name": "Example Name", "password": PASSWORD}
            mismatch = proxy.post(SIGNUP, json=payload, headers={"Origin": "https://another.example",
                                                                "X-Forwarded-Host": "another.example", "X-Forwarded-Proto": "https"})
            self.assertEqual(mismatch.status_code, 403)
            result = proxy.post(SIGNUP, json=payload, headers={"Origin": "https://mo.example"})
            self.assertEqual(result.status_code, 201, result.text)
            self.assertIn("Secure", result.headers["set-cookie"])
            self.assertIn("HttpOnly", result.headers["set-cookie"])

    def test_account_cannot_read_or_mutate_another_workspace_or_use_worker_routes(self):
        other = self.enterContext(TestClient(self.app))
        first = self.signup(self.client).json()
        second = self.signup(other, username="example.two", name="Another User").json()
        owner_headers = {"X-CSRF-Token": first["csrf_token"]}
        other_headers = {"X-CSRF-Token": second["csrf_token"]}
        content = lab_pdf([("ASAT", "44", "UI/L")], "01/03/2025")
        path = self.upload(self.client, first["csrf_token"], content)
        self.assertEqual(self.client.post(path + "/extract", headers=owner_headers).status_code, 200)
        self.assertEqual(other.get(DOCUMENTS).json(), {"documents": []})
        for suffix in ("", "/file", "/extraction", "/artifact"):
            self.assertEqual(other.get(path + suffix).status_code, 404)
        self.assertEqual(other.post(path + "/extract", headers=other_headers).status_code, 404)
        self.assertEqual(other.delete(path, headers=other_headers).status_code, 404)
        self.assertEqual(other.delete("/api/v1/patient/extractions", headers=other_headers).json(), {"documents_reset": 0})
        self.assertEqual(self.client.get(path + "/artifact").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/documents").status_code, 401)
        worker_headers = {"Authorization": "Bearer worker-demo-only"}
        self.assertEqual(self.client.get("/api/v1/documents", headers=worker_headers).json(), {"documents": []})
        self.assertEqual(other.get(PROFILE).json()["name"], "Another User")
        preview = self.client.get(path + "/file")
        self.assertEqual(preview.content, content)
        self.assertIn("inline", preview.headers["content-disposition"])
        self.assertIn("frame-ancestors 'self'", preview.headers["content-security-policy"])
        attachment = self.client.get(path + "/file?download=true")
        self.assertIn("attachment", attachment.headers["content-disposition"])
        self.assertIn("frame-src 'self'", self.client.get("/").headers["content-security-policy"])
        self.assertIn("frame-ancestors 'none'", self.client.get("/").headers["content-security-policy"])

    def test_patient_upload_uses_pdf_limit_and_reset_clears_only_own_answers(self):
        owner = self.signup().json()
        headers = {"X-CSRF-Token": owner["csrf_token"]}
        large = self.upload(self.client, owner["csrf_token"], b"%PDF-1.7" + b" " * (2 * 1024 * 1024))
        self.assertEqual(self.client.delete(large, headers=headers).status_code, 204)
        rejected = self.client.post(DOCUMENTS, headers=headers,
                                    files={"file": ("large.pdf", b"%PDF-1.7" + b" " * (3 * 1024 * 1024))})
        self.assertEqual(rejected.status_code, 413)
        content = lab_pdf([("ASAT", "44", "UI/L")], "01/03/2025")
        path = self.upload(self.client, owner["csrf_token"], content)
        self.assertEqual(self.client.post(path + "/extract", headers=headers).status_code, 200)
        dashboard_path = "/api/v1/patient/dashboard"
        question = next(item for item in self.client.get(dashboard_path).json()["questions"]
                        if item["id"] == "parental_hip_fracture")
        api = f"/api/v1/patient/assessment/patients/{question['patient_key']}/answers/{question['id']}"
        outsider = self.enterContext(TestClient(self.app))
        other = self.signup(outsider, username="other.user").json()
        foreign = outsider.put(api, headers={"X-CSRF-Token": other["csrf_token"]}, json={"answer": "yes"})
        self.assertEqual(foreign.status_code, 404)
        answer = self.client.put(api, headers=headers, json={"answer": "yes"})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertIn("yes", [item["answer"] for item in answer.json()["questions"]])

        started = threading.Event()
        resume = threading.Event()
        save_answer = Store.save_answer

        def pause_answer(store, *args, **kwargs):
            started.set()
            if not resume.wait(timeout=10):
                raise TimeoutError("Test answer was not resumed.")
            return save_answer(store, *args, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as executor, patch.object(Store, "save_answer", pause_answer):
            pending = executor.submit(self.client.put, api, headers=headers, json={"answer": "no"})
            try:
                self.assertTrue(started.wait(timeout=10))
                reset = self.client.delete("/api/v1/patient/extractions", headers=headers)
                self.assertEqual(reset.json(), {"documents_reset": 1})
            finally:
                resume.set()
            self.assertEqual(pending.result(timeout=10).status_code, 409)

        self.assertEqual(self.client.get(dashboard_path).json()["recommendations"], [])
        self.assertEqual(self.client.get(path + "/file").content, content)
        self.assertEqual(self.client.post(path + "/extract", headers=headers).status_code, 200)
        question = next(item for item in self.client.get(dashboard_path).json()["questions"]
                        if item["id"] == "parental_hip_fracture")
        self.assertIsNone(question["answer"])

    def test_bulk_delete_removes_only_account_documents_answers_and_original_bytes(self):
        owner = self.signup().json()
        headers = {"X-CSRF-Token": owner["csrf_token"]}
        outsider = self.enterContext(TestClient(self.app))
        other = self.signup(outsider, username="unrelated.user").json()
        self.assertEqual(self.client.patch(PROFILE, headers=headers, json={"age": 45}).status_code, 200)
        content = lab_pdf([("ASAT", "44", "UI/L")], "01/03/2025")
        paths = [self.upload(self.client, owner["csrf_token"], content) for _ in range(2)]
        unaffected = self.upload(outsider, other["csrf_token"], content)
        self.assertEqual(self.client.post(paths[0] + "/extract", headers=headers).status_code, 200)
        dashboard = self.client.get("/api/v1/patient/dashboard").json()
        question = next(item for item in dashboard["questions"] if item["id"] == "parental_hip_fracture")
        answer_path = f"/api/v1/patient/assessment/patients/{question['patient_key']}/answers/{question['id']}"
        self.assertEqual(self.client.put(answer_path, headers=headers, json={"answer": "yes"}).status_code, 200)
        workspace = self.app.state.accounts.workspace(owner["user"]["id"])
        self.assertEqual(len(list(workspace.uploads.glob("*.pdf"))), 2)
        self.assertEqual(self.client.delete(DOCUMENTS).status_code, 403)
        with TestClient(self.app) as anonymous:
            self.assertEqual(anonymous.delete(DOCUMENTS).status_code, 401)

        answer_ready = threading.Event()
        extraction_ready = threading.Event()
        resume = threading.Event()
        save_answer = Store.save_answer
        save_extraction = Store.save_extraction

        def paused_answer(store, *args, **kwargs):
            answer_ready.set()
            if not resume.wait(timeout=10):
                raise TimeoutError("Test answer did not resume.")
            return save_answer(store, *args, **kwargs)

        def paused_extraction(store, *args, **kwargs):
            extraction_ready.set()
            if not resume.wait(timeout=10):
                raise TimeoutError("Test extraction did not resume.")
            return save_extraction(store, *args, **kwargs)

        with ThreadPoolExecutor(max_workers=2) as executor, patch.object(Store, "save_answer", paused_answer), \
                patch.object(Store, "save_extraction", paused_extraction):
            answer = executor.submit(self.client.put, answer_path, headers=headers, json={"answer": "no"})
            extraction = executor.submit(self.client.post, paths[1] + "/extract", headers=headers)
            try:
                self.assertTrue(answer_ready.wait(timeout=10))
                self.assertTrue(extraction_ready.wait(timeout=10))
                deleted = self.client.delete(DOCUMENTS, headers=headers)
                self.assertEqual(deleted.status_code, 200, deleted.text)
                self.assertEqual(deleted.json(), {"documents_deleted": 2})
            finally:
                resume.set()
            self.assertEqual(answer.result(timeout=10).status_code, 409)
            self.assertEqual(extraction.result(timeout=10).status_code, 404)

        self.assertEqual(self.client.get(DOCUMENTS).json(), {"documents": []})
        self.assertEqual(self.client.get("/api/v1/patient/dashboard").json()["recommendations"], [])
        self.assertEqual(self.client.get(PROFILE).json()["age"], 45)
        self.assertEqual(self.client.get(SESSION).status_code, 200)
        self.assertEqual(workspace.answers(), {})
        self.assertEqual(list(workspace.uploads.glob("*.pdf")), [])
        with workspace.connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM results").fetchone()[0], 0)
        self.assertEqual(self.client.get(paths[0] + "/file").status_code, 404)
        self.assertEqual(outsider.get(unaffected + "/file").content, content)
        self.assertEqual(self.client.delete(DOCUMENTS, headers=headers).json(), {"documents_deleted": 0})

    def test_bulk_delete_reconciles_interrupted_physical_cleanup(self):
        owner = self.signup().json()
        headers = {"X-CSRF-Token": owner["csrf_token"]}
        path = self.upload(self.client, owner["csrf_token"], b"%PDF-1.7\nSynthetic fixture")
        workspace = self.app.state.accounts.workspace(owner["user"]["id"])
        original = workspace.file_path(path.rsplit("/", 1)[1])
        with patch.object(Store, "_remove_deleted_files", side_effect=OSError("private simulated file failure")):
            failed = self.client.delete(DOCUMENTS, headers=headers)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("private", failed.text)
        self.assertEqual(workspace.list(), [])
        self.assertTrue(original.is_file())
        self.assertEqual(self.client.get(DOCUMENTS).json(), {"documents": []})
        self.assertFalse(original.exists())


if __name__ == "__main__":
    unittest.main()
