"""Model-connector tests (#95): no network. Backends are faked so the model is never called."""

import unittest
from unittest.mock import patch

from ap_eye.model import (analyze_anomaly, build_summary, load_config, render_prompt,
                          separate_fields, ModelUnavailable)
from ap_eye.model.backends.ollama import OllamaBackend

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
        # 관측값·기준값·사유(발동 규칙)만 남는다. API 이름·구간·이상 여부·요청자는 없다.
        self.assertEqual(set(summary), {"suspected_rules"})
        self.assertEqual([item["rule"] for item in summary["suspected_rules"]], ["r"])
        self.assertEqual(summary["suspected_rules"][0]["observed"], {"distinct_ids": 20})

    def test_prompt_contains_only_summary_values(self):
        summary = build_summary(ANOMALY)
        system, user = render_prompt(summary)
        self.assertIn("정상/보류/BOLA", system)
        self.assertIn("distinct_ids=20", user)
        self.assertNotIn("Bearer", user)

    def test_api_id_and_window_are_not_sent(self):
        # #107 계약·#95 완료조건: 요약값(관측값·기준값·사유)만 보낸다
        anomaly = {**ANOMALY, "api_id": "GET /api/records?token=secret", "actor": "user-7"}
        summary = build_summary(anomaly)
        system, user = render_prompt(summary)
        for text in ("/api/records", "token", "secret", "user-7", "300"):
            self.assertNotIn(text, user)
        self.assertNotIn("api_id", summary)

    def test_non_object_anomaly_rejected(self):
        with self.assertRaises(ValueError):
            build_summary("not an object")

    def test_unsafe_rule_name_dropped(self):
        summary = build_summary({
            "api_id": "GET /x", "alert": True,
            "signals": {"ok_rule": {"matched": True, "observed": {"distinct_ids": 9}, "limits": {}},
                        "bad name <script>": {"matched": True, "observed": {"distinct_ids": 9}, "limits": {}}},
        })
        self.assertEqual([item["rule"] for item in summary["suspected_rules"]], ["ok_rule"])

    def test_unsupported_scope_rejected(self):
        with self.assertRaises(ValueError):
            build_summary(ANOMALY, data_scope="full")


class ConnectorResultTest(unittest.TestCase):
    def test_ok_returns_explanation_and_transfer_policy(self):
        backend = FakeBackend()
        result = analyze_anomaly(ANOMALY, backend=backend, config=CONFIG)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "fake:test")
        self.assertTrue(result["explanation"])
        # 보낸 내용 사본(sent) 대신 적용한 전송 범위만 남긴다 (#107 계약)
        self.assertEqual(result["transfer_policy"], "summary")
        self.assertNotIn("sent", result)
        self.assertIn("many_objects", backend.calls[0][1])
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
        result = analyze_anomaly("not an object", backend=FakeBackend(), config=CONFIG)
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
        with self.assertRaises(ValueError):
            self._load_with(data_scope="full")

    def test_remote_endpoint_rejected(self):
        # 로컬 전용 보장: 원격 주소면 설정 검증에서 거부해 데이터가 밖으로 못 나가게 한다.
        with self.assertRaises(ValueError):
            self._load_with(endpoint="http://evil.example.com:11434")

    def test_loopback_endpoint_allowed(self):
        self.assertEqual(self._load_with(endpoint="http://127.0.0.1:11434")["endpoint"],
                         "http://127.0.0.1:11434")

    def _load_with(self, **overrides):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({**CONFIG, **overrides}), encoding="utf-8")
            return load_config(path)


class ConfigFailureTest(unittest.TestCase):
    def test_missing_config_degrades_to_unavailable(self):
        # 설정을 못 읽어도 예외가 아니라 "분석 불가"로 — 1차 분석·검사는 계속 돈다.
        with patch("ap_eye.model.connector.load_config", side_effect=FileNotFoundError("no config")):
            result = analyze_anomaly(ANOMALY, backend=FakeBackend())
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["explanation"])


class SkipTest(unittest.TestCase):
    def test_insufficient_baseline_skips_model(self):
        backend = FakeBackend()
        result = analyze_anomaly({"api_id": "GET /x", "status": "insufficient_baseline", "signals": {}},
                                 backend=backend, config=CONFIG)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(backend.calls, [])  # 모델을 부르지 않는다

    def test_no_anomaly_skips_model(self):
        backend = FakeBackend()
        quiet = {"api_id": "GET /x", "status": "ok", "alert": False,
                 "signals": {"burst": {"matched": False, "observed": {"requests": 3}, "limits": {}}}}
        result = analyze_anomaly(quiet, backend=backend, config=CONFIG)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(backend.calls, [])


class OllamaParseTest(unittest.TestCase):
    def test_normal_reply_returns_text(self):
        self.assertEqual(OllamaBackend._content(
            {"done": True, "done_reason": "stop", "message": {"content": "ok"}}), "ok")

    def test_truncated_reply_rejected(self):
        with self.assertRaises(ValueError):
            OllamaBackend._content({"done_reason": "length", "message": {"content": "중간에..."}})

    def test_error_reply_is_unavailable(self):
        with self.assertRaises(ModelUnavailable):
            OllamaBackend._content({"error": "model not found"})


if __name__ == "__main__":
    unittest.main()
