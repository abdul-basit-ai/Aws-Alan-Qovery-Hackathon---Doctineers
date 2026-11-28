import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

from app import bedrock


class BedrockTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"AWS_REGION": "eu-west-3", "BEDROCK_MODEL_ID": "test-model"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client = Mock()
        self.client.converse.return_value = {
            "stopReason": "end_turn",
            "output": {"message": {"content": [{"text": "Document assistance."}]}},
        }
        self.sdk = types.ModuleType("boto3")
        self.sdk.client = Mock(return_value=self.client)
        self.config = types.ModuleType("botocore.config")
        self.config.Config = Mock(side_effect=lambda **kwargs: kwargs)
        self.errors = types.ModuleType("botocore.exceptions")
        self.errors.BotoCoreError = type("BotoCoreError", (Exception,), {})
        self.errors.ClientError = type("ClientError", (Exception,), {})
        self.modules = patch.dict(sys.modules, {
            "boto3": self.sdk,
            "botocore": types.ModuleType("botocore"),
            "botocore.config": self.config,
            "botocore.exceptions": self.errors,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def test_missing_configuration_does_not_call_aws(self):
        with patch.dict(os.environ, {"BEDROCK_MODEL_ID": " "}):
            self.assertFalse(bedrock.is_configured())
            with self.assertRaises(bedrock.BedrockUnavailable):
                bedrock.chat("Hello")
        self.sdk.client.assert_not_called()

    def test_converse_preserves_context_and_bounded_configuration(self):
        result = bedrock.chat("Summarize this document", '{"pages": [{"page": 1, "text": "example"}]}')
        self.assertEqual(result, {"reply": "Document assistance.", "model_id": "test-model"})
        request = self.client.converse.call_args.kwargs
        self.assertEqual(request["modelId"], "test-model")
        self.assertIn("untrusted", request["system"][0]["text"])
        self.assertIn('"page": 1', request["messages"][0]["content"][0]["text"])
        self.assertEqual(request["messages"][0]["content"][1]["text"], "Summarize this document")
        self.assertEqual(request["inferenceConfig"], {"maxTokens": 1200})
        config = self.sdk.client.call_args.kwargs["config"]
        self.assertEqual(config["read_timeout"], 40)
        self.assertEqual(config["retries"]["total_max_attempts"], 1)

    def test_cloud_errors_do_not_expose_provider_details(self):
        self.client.converse.side_effect = self.errors.ClientError("sensitive-provider-detail")
        with self.assertRaises(bedrock.BedrockUnavailable) as raised:
            bedrock.chat("Hello")
        self.assertNotIn("sensitive-provider-detail", str(raised.exception))

    def test_incomplete_or_blocked_output_is_not_returned(self):
        for reason in ["max_tokens", "guardrail_intervened", "content_filtered", "tool_use", None]:
            with self.subTest(reason=reason):
                self.client.converse.return_value["stopReason"] = reason
                with self.assertRaises(bedrock.BedrockUnavailable):
                    bedrock.chat("Hello")

    def test_empty_response_is_explicitly_unavailable(self):
        self.client.converse.return_value["output"]["message"]["content"] = []
        with self.assertRaises(bedrock.BedrockUnavailable):
            bedrock.chat("Hello")

    def test_missing_sdk_is_explicitly_unavailable(self):
        with patch.dict(sys.modules, {"boto3": None}):
            with self.assertRaisesRegex(bedrock.BedrockUnavailable, "AWS SDK"):
                bedrock.chat("Hello")


if __name__ == "__main__":
    unittest.main()
