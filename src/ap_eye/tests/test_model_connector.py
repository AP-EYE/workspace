"""Model-connector tests (#95): no network. Backends are faked so the model is never called."""

import unittest

from ap_eye.model import (analyze_anomaly, build_summary, load_config, render_prompt,
                          separate_fields, ModelUnavailable)

CONFIG = {"backend": "ollama", "model": "test-model", "endpoint": "http://localhost:11434",
          "timeout_seconds": 5, "data_scope": "summary"}

ANOMALY = {
    "api_id": "GET /api/records/{id}", "duration_seconds": 300, "alert": True,
    "signals": {
        "many_objects": {"matched": True,
                         "observed": {"distinct_ids": 20, "distinct_ratio": 1.0},
                         "limits": {"distinct_ids_high": 6, "distinct_ratio_high": 0.4}},
        "burst": {"matched": False, "observed": {"requests": 5}, "limits": {}},
    },
}


class FakeBackend:
    def __init__(self, text="distinct_ids가 기준을 크게 넘어 의심됩니다."):
        self.name, self._text, self.calls = "fake:test", text, []

    def generate(self, system, user):
        self.calls.append((system, user))
        return self._text


class UnavailableBackend:
    name = "fake:down"

    def generate(self, system, user):
        raise ModelUnavailable("connection refused")


class BrokenBackend:
    name = "fake:broken"

    def generate(self, system, user):
        raise RuntimeError("boom")


class EmptyBackend:
    name = "fake:empty"

    def generate(self, system, user):
        return "   "


class SummaryScopeTest(unittest.TestCase):
    def test_only_matched_rules_and_numbers_leave(self):
        leaky = {
            "api_id": "GET /x", "actor": "user-7", "duration_seconds": 300, "alert": True,
            "authorization": "Bearer secret", "raw_body": "{...}",
            "signals": {"r": {"matched": True,
                              "observed": {"distinct_ids": 20, "raw_token": "secret", "note": "body"},
                              "limits": {"distinct_ids_high": 6}},
                        "quiet": {"matched": False, "observed": {"requests": 3}, "limits": {}}},
        }
        summary = build_summary(leaky)
        self.assertEqual(set(summary), {"api_id", "window_seconds", "anomaly", "suspected_rules"})
        self.assertNotIn("actor", summary)
        self.assertEqual([item["rule"] for item in summary["suspected_rules"]], ["r"])
        self.assertEqual(summary["suspected_rules"][0]["observed"], {"distinct_ids": 20})

    def test_prompt_contains_only_summary_values(self):
        summary = build_summary(ANOMALY)
        system, user = render_prompt(summary)
        self.assertIn("정상/보류/BOLA", system)
        self.assertIn("distinct_ids=20", user)
        self.assertNotIn("Bearer", user)

    def test_api_id_required(self):
        with self.assertRaises(ValueError):
            build_summary({"signals": {}})

    def test_unsupported_scope_rejected(self):
        with self.assertRaises(ValueError):
            build_summary(ANOMALY, data_scope="full")


class ConnectorResultTest(unittest.TestCase):
    def test_ok_returns_explanation_and_sent_summary(self):
        backend = FakeBackend()
        result = analyze_anomaly(ANOMALY, backend=backend, config=CONFIG)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "fake:test")
        self.assertTrue(result["explanation"])
        self.assertEqual([r["rule"] for r in result["sent"]["suspected_rules"]], ["many_objects"])
        self.assertEqual(len(backend.calls), 1)

    def test_unavailable_backend_degrades_without_explanation(self):
        result = analyze_anomaly(ANOMALY, backend=UnavailableBackend(), config=CONFIG)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["explanation"])
        self.assertIn("connection refused", result["error"])

    def test_backend_exception_becomes_error_result(self):
        result = analyze_anomaly(ANOMALY, backend=BrokenBackend(), config=CONFIG)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["explanation"])
        self.assertIn("boom", result["error"])

    def test_empty_response_is_error(self):
        result = analyze_anomaly(ANOMALY, backend=EmptyBackend(), config=CONFIG)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["explanation"])

    def test_factory_failure_does_not_raise(self):
        def factory(_config):
            raise ModelUnavailable("ollama not installed")
        result = analyze_anomaly(ANOMALY, config=CONFIG, backend_factory=factory)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["explanation"])

    def test_invalid_anomaly_is_error(self):
        result = analyze_anomaly({"signals": {}}, backend=FakeBackend(), config=CONFIG)
        self.assertEqual(result["status"], "error")


class SeparationTest(unittest.TestCase):
    def test_result_never_carries_a_verdict(self):
        result = analyze_anomaly(ANOMALY, backend=FakeBackend(), config=CONFIG)
        self.assertNotIn("verdict", result)
        self.assertEqual(result["meaning"], "LLM 보조 설명이며 BOLA 판정이 아님")

    def test_separate_fields_keeps_explanation_and_verdict_apart(self):
        explanation = analyze_anomaly(ANOMALY, backend=FakeBackend(), config=CONFIG)
        verdict = {"verdict": "BOLA", "reason": "비공개 객체를 다른 계정이 조회"}
        record = separate_fields(ANOMALY, explanation, verdict)
        self.assertEqual(record["ai_explanation"]["status"], "ok")
        self.assertEqual(record["verdict"]["verdict"], "BOLA")
        self.assertNotIn("verdict", record["ai_explanation"])


class ConfigTest(unittest.TestCase):
    def test_default_config_is_valid(self):
        config = load_config()
        self.assertEqual(config["backend"], "ollama")
        self.assertEqual(config["data_scope"], "summary")
        self.assertGreater(config["timeout_seconds"], 0)

    def test_bad_data_scope_rejected(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({**CONFIG, "data_scope": "full"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()
