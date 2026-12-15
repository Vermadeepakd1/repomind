from tests import _env  # noqa: F401  (must run before app imports)

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import errors as genai_errors

from app import llm
from app.reliability import retry_call


def _client_error(code: int, status: str):
    return genai_errors.ClientError(code, {"error": {"code": code, "status": status, "message": status}})


def _response(text):
    return SimpleNamespace(text=text)


class LLMFallbackTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(llm, "model_chain", ["primary", "fallback"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ask(self, side_effect):
        with patch.object(llm.client.models, "generate_content", side_effect=side_effect) as generate:
            with self.assertLogs("app.llm", level="WARNING"):
                try:
                    return llm.ask_gemini("How?", "context"), generate
                except Exception as error:
                    return error, generate

    def test_falls_back_when_primary_quota_is_exhausted(self):
        answer, generate = self._ask([_client_error(429, "RESOURCE_EXHAUSTED"), _response("From fallback.")])
        self.assertEqual(answer, "From fallback.")
        models = [call.kwargs["model"] for call in generate.call_args_list]
        self.assertEqual(models, ["primary", "fallback"])

    def test_quota_errors_are_not_retried_on_the_same_model(self):
        error, generate = self._ask([_client_error(429, "RESOURCE_EXHAUSTED")] * 2)
        self.assertIsInstance(error, llm.LLMQuotaExceededError)
        self.assertEqual(generate.call_count, 2)

    def test_empty_answer_moves_to_next_model(self):
        answer, _ = self._ask([_response(None), _response("Real answer.")])
        self.assertEqual(answer, "Real answer.")

    def test_non_quota_failure_is_reported_as_unavailable(self):
        error, _ = self._ask([_client_error(404, "NOT_FOUND"), _client_error(429, "RESOURCE_EXHAUSTED")])
        self.assertIsInstance(error, llm.LLMUnavailableError)


class RetryCallTests(unittest.TestCase):
    def test_should_retry_false_stops_immediately(self):
        calls = []

        def operation():
            calls.append(1)
            raise ValueError("permanent")

        with self.assertRaises(ValueError):
            retry_call(operation, "op", should_retry=lambda error: False)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
