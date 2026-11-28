import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app import gateway, llm
from scripts.run_local import load_environment


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.settings = {
            "LLM_PROVIDER": "gateway", "GATEWAY_BASE_URL": "https://gateway.example.test",
            "GATEWAY_API_KEY": "synthetic-app-key", "GATEWAY_MODEL_ID": "claude-sonnet",
            "AWS_REGION": "", "BEDROCK_MODEL_ID": "",
        }
        self.environment = patch.dict(os.environ, self.settings)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client_type = httpx.Client

    def transport(self, handler):
        return patch.object(gateway.httpx, "Client", side_effect=lambda **kwargs: self.client_type(
            transport=httpx.MockTransport(handler), **kwargs
        ))

    def response(self, **overrides):
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Document assistance."}], **overrides}

    def test_app_key_and_model_are_sent_using_messages_format_without_aws(self):
        captured = []

        def handle(request):
            captured.append(request)
            return httpx.Response(200, json=self.response())

        with self.transport(handle):
            self.assertTrue(llm.is_configured())
            result = llm.chat("Explain the document", '{"page":1,"text":"Synthetic text"}')
        self.assertEqual(result, {"reply": "Document assistance.", "model_id": "claude-sonnet"})
        request = captured[0]
        self.assertEqual(str(request.url), "https://gateway.example.test/v1/messages")
        self.assertEqual(request.headers["authorization"], "Bearer synthetic-app-key")
        self.assertEqual(request.headers["anthropic-version"], "2023-06-01")
        self.assertEqual(request.extensions["timeout"]["connect"], 5)
        body = json.loads(request.content)
        self.assertEqual(body["model"], "claude-sonnet")
        self.assertEqual(body["max_tokens"], 1200)
        self.assertIn("untrusted", body["system"])
        self.assertIn("Synthetic text", body["messages"][0]["content"][0]["text"])
        self.assertNotIn("synthetic-app-key", request.content.decode())

    def test_versioned_base_does_not_duplicate_v1(self):
        with patch.dict(os.environ, {"GATEWAY_BASE_URL": "https://gateway.example.test/v1/"}):
            self.assertEqual(gateway.endpoint(), "https://gateway.example.test/v1/messages")

    def test_missing_app_key_never_uses_coding_key_or_bedrock(self):
        with patch.dict(os.environ, {
            "GATEWAY_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": "synthetic-coding-key",
            "HACKATHON_AI_CODING_KEY": "synthetic-coding-key", "AWS_REGION": "eu-west-3", "BEDROCK_MODEL_ID": "test",
        }), patch.object(llm.bedrock, "chat") as bedrock_call:
            self.assertFalse(llm.is_configured())
            with self.assertRaises(llm.ClaudeUnavailable):
                llm.chat("Hello")
            bedrock_call.assert_not_called()

    def test_rejects_insecure_or_credential_bearing_base_urls(self):
        for base in ["http://gateway.example.test", "https://key@gateway.example.test", "https://gateway.example.test?key=x", "https://gateway.example.test#x", ""]:
            with self.subTest(base=base), patch.dict(os.environ, {"GATEWAY_BASE_URL": base}):
                self.assertFalse(gateway.is_configured())

    def test_redirect_is_not_followed_with_application_credential(self):
        requests = []

        def redirect(request):
            requests.append(request)
            return httpx.Response(307, headers={"location": "https://another.example.test/v1/messages"})

        with self.transport(redirect), self.assertRaises(llm.ClaudeUnavailable):
            llm.chat("Hello")
        self.assertEqual(len(requests), 1)

    def test_error_body_is_not_exposed_and_no_automatic_retry(self):
        for status in [401, 403, 429, 500]:
            requests = []

            def failure(request):
                requests.append(request)
                return httpx.Response(status, text="private-provider-detail synthetic-app-key")

            with self.subTest(status=status), self.transport(failure):
                with self.assertRaises(llm.ClaudeUnavailable) as raised:
                    llm.chat("Hello")
                self.assertNotIn("private-provider-detail", str(raised.exception))
                self.assertNotIn("synthetic-app-key", str(raised.exception))
            self.assertEqual(len(requests), 1)

    def test_partial_empty_or_invalid_responses_are_unavailable(self):
        responses = [
            httpx.Response(200, json=self.response(stop_reason="max_tokens")),
            httpx.Response(200, json=self.response(content=[])),
            httpx.Response(200, json=self.response(content="invalid")),
            httpx.Response(200, json=[]),
            httpx.Response(200, text="not-json"),
        ]
        for response in responses:
            with self.subTest(response=response.content), self.transport(lambda request: response):
                with self.assertRaises(llm.ClaudeUnavailable):
                    llm.chat("Hello")

    def test_timeout_is_sanitized(self):
        def timeout(request):
            raise httpx.ReadTimeout("private-provider-detail", request=request)

        with self.transport(timeout), self.assertRaises(llm.ClaudeUnavailable) as raised:
            llm.chat("Hello")
        self.assertNotIn("private-provider-detail", str(raised.exception))


class LocalLauncherTests(unittest.TestCase):
    def test_loads_only_allowed_values_without_overriding_process_settings(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"APP_ENV": "production"}, clear=True):
            path = Path(directory) / ".env"
            path.write_text('APP_ENV=development\nGATEWAY_MODEL_ID="claude-sonnet"\nGATEWAY_API_KEY=synthetic-app-key\nHACKATHON_AI_CODING_KEY=must-not-load\nPYTHONPATH=must-not-load\n', encoding="utf-8")
            load_environment(path)
            self.assertEqual(os.environ["APP_ENV"], "production")
            self.assertEqual(os.environ["GATEWAY_MODEL_ID"], "claude-sonnet")
            self.assertEqual(os.environ["GATEWAY_API_KEY"], "synthetic-app-key")
            self.assertNotIn("HACKATHON_AI_CODING_KEY", os.environ)
            self.assertNotIn("PYTHONPATH", os.environ)


if __name__ == "__main__":
    unittest.main()
