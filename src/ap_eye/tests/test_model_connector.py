"""Model-connector tests (#95): no network. Backends are faked so the model is never called."""

import unittest
from unittest.mock import patch

from ap_eye.model import (ERROR_CODES, analyze_anomaly, build_summary, load_config, render_prompt,
                          separate_fields, ModelResponseError, ModelUnavailable)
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


class TruncatedBackend:
    name = "fake:truncated"

    def generate(self, system, user):
        raise ModelResponseError("cut off", code="response_truncated")


class TimeoutBackend:
    name = "fake:slow"

    def generate(self, system, user):
        raise ModelUnavailable("timed out", code="model_timeout")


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

    def test_prompt_gives_computed_comparisons_and_metric_meanings(self):
        # #142: 소형 모델이 배율을 틀리게 계산하고(1.0 대 30.0을 "절반") 요청 간격을 "응답 지연"으로
        # 읽었다. 비교는 코드가 계산하고 지표 뜻을 같이 준다.
        screen = {"signals": {
            "burst": {"matched": True, "observed": {"requests": 20, "median_gap_seconds": 1.0},
                      "limits": {"requests": 5, "median_gap_seconds": 30.0}},
            "denials": {"matched": True, "observed": {"error_ratio": 0.25}, "limits": {"error_ratio": 0.0}}}}
        system, user = render_prompt(build_summary(screen))
        self.assertIn("requests=20 (요청 수): 관측 20, 기준 5 → 관측이 기준보다 높음, 기준의 4배", user)
        self.assertIn("median_gap_seconds=1.0 (요청 사이 간격의 중앙값, 초 단위): 관측 1초, 기준 30초"
                      " → 관측이 기준보다 낮음, 기준의 약 1/30", user)
        # 비율은 퍼센트로 준다(0.25를 "0.25%"로 쓰지 않게). 기준 0이면 배율 없이 높음·낮음만
        self.assertIn("error_ratio=0.25 (오류 응답 비율): 관측 25%, 기준 0% → 관측이 기준보다 높음,"
                      " 기준이 0이라 배율 없음\n", user)
        self.assertNotIn("N배", system)  # 형식 예시를 넣으면 qwen2.5:3b가 그대로 베꼈다
        # 규칙의 뜻도 같이 준다(서로 다른 객체가 많은 것을 "중복 요청"으로 읽지 않게)
        self.assertIn("요청 급증(burst): 요청 수가 평소보다 많고 요청 사이 간격이 평소보다 짧음", user)
        self.assertIn("직접 다시 계산하지 마라", system)
        self.assertIn("마크다운 기호", system)
        self.assertIn("규칙마다 한 문장씩", system)

    def test_limit_names_are_paired_with_their_metric(self):
        # evaluate는 기준을 지표 이름으로 주지만 손으로 만든 입력은 기준 이름(distinct_ids_high 등)을 쓴다
        system, user = render_prompt(build_summary(ANOMALY))
        self.assertIn("distinct_ids=20 (서로 다른 객체 수): 관측 20, 기준 6 → 관측이 기준보다 높음, 기준의 3.3배", user)
        gap = {"signals": {"burst": {"matched": True, "observed": {"median_gap_seconds": 0.4},
                                     "limits": {"median_gap_low": 2.0}}}}
        self.assertIn("관측 0.4초, 기준 2초 → 관측이 기준보다 낮음, 기준의 약 1/5", render_prompt(build_summary(gap))[1])
        small = {"signals": {"burst": {"matched": True, "observed": {"median_gap_seconds": 0.04, "requests": 1200},
                                       "limits": {"median_gap_seconds": 2.0, "requests": 30}}}}
        small_prompt = render_prompt(build_summary(small))[1]
        self.assertIn("관측 0.04초, 기준 2초 → 관측이 기준보다 낮음, 기준의 약 1/50", small_prompt)  # "0초"로 줄이지 않는다
        self.assertIn("관측 1200, 기준 30 → 관측이 기준보다 높음, 기준의 40배", small_prompt)
        unpaired = {"signals": {"r": {"matched": True, "observed": {"requests": 7}, "limits": {"other": 3}}}}
        self.assertIn("requests=7 (요청 수): 관측 7, 기준 없음", render_prompt(build_summary(unpaired))[1])

    def test_zero_and_extreme_values_never_break_the_request(self):
        # #143 리뷰: 요청 간격 0초(같은 초에 몰린 요청)에서 1 / ratio가 0으로 나눠 상세 분석이 실패했다
        burst = {"alert": True, "signals": {"burst": {"matched": True,
                 "observed": {"requests": 20, "median_gap_seconds": 0},
                 "limits": {"requests": 5, "median_gap_seconds": 30}}}}
        self.assertIn("관측 0초, 기준 30초 → 관측이 기준보다 낮음, 관측이 0이라 배율 없음",
                      render_prompt(build_summary(burst))[1])
        backend = FakeBackend()
        result = analyze_anomaly(burst, backend=backend, config=CONFIG)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(backend.calls), 1)
        # 나눗셈이 넘치거나 0이 되는 극단값도 예외 없이 배율만 뺀다
        for observed, limit in ((5e-324, 30.0), (1e308, 1e-308), (30.0, 5e-324), (1e-300, 1e300)):
            with self.subTest(observed=observed, limit=limit):
                extreme = {"signals": {"r": {"matched": True, "observed": {"requests": observed},
                                             "limits": {"requests": limit}}}}
                self.assertIn("배율 없음", render_prompt(build_summary(extreme))[1])
        huge = {"signals": {"r": {"matched": True, "observed": {"requests": 1e307, "error_ratio": 1e307},
                                  "limits": {"requests": 1, "error_ratio": 0.1}}}}
        prompt = render_prompt(build_summary(huge))[1]
        self.assertIn("관측 1e+307", prompt)  # 수백 자리 숫자로 풀어 쓰지 않는다
        self.assertLess(len(prompt), 400)

    def test_prompt_failure_becomes_an_error_result(self):
        # 프롬프트를 만들다 예상하지 못한 오류가 나도 연결부는 예외를 던지지 않는다
        backend = FakeBackend()
        with patch("ap_eye.model.connector.render_prompt", side_effect=ArithmeticError("unexpected")):
            result = analyze_anomaly(ANOMALY, backend=backend, config=CONFIG)
        self.assertEqual((result["status"], result["error_code"]), ("error", "invalid_input"))
        self.assertEqual(backend.calls, [])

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
        self.assertEqual(result["error_code"], "model_unreachable")

    def test_backend_exception_becomes_error_result(self):
        result = analyze_anomaly(ANOMALY, backend=BrokenBackend(), config=CONFIG)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["explanation"])
        self.assertEqual(result["error_code"], "backend_error")

    def test_empty_response_is_error(self):
        result = analyze_anomaly(ANOMALY, backend=EmptyBackend(), config=CONFIG)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["explanation"])

    def test_markdown_marks_are_removed_from_the_explanation(self):
        # #142: 화면은 설명을 평문으로 보여주므로 **·#·`·목록 기호가 그대로 보였다
        text = "## 요약\n1. **규칙 'burst'**: `requests`가 기준의 4배입니다.\n- 오류 비율도 높습니다."
        result = analyze_anomaly(ANOMALY, backend=FakeBackend(text), config=CONFIG)
        self.assertEqual(result["explanation"],
                         "요약\n규칙 'burst': requests가 기준의 4배입니다.\n오류 비율도 높습니다.")
        numbers = analyze_anomaly(ANOMALY, backend=FakeBackend("1.0초 간격입니다.\n2. 오류가 늘었습니다."),
                                  config=CONFIG)["explanation"]
        self.assertEqual(numbers, "1.0초 간격입니다.\n오류가 늘었습니다.")  # 값의 소수점은 남긴다
        self.assertIn("median_gap_seconds", analyze_anomaly(  # 지표 이름의 밑줄 하나는 남는다
            ANOMALY, backend=FakeBackend("median_gap_seconds가 짧습니다."), config=CONFIG)["explanation"])
        only_marks = analyze_anomaly(ANOMALY, backend=FakeBackend("** ``"), config=CONFIG)
        self.assertEqual((only_marks["status"], only_marks["error_code"]), ("error", "empty_response"))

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
        self.assertEqual(result["error_code"], "config_invalid")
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
        with self.assertRaises(ModelUnavailable) as caught:
            OllamaBackend._content({"error": "model not found"})
        self.assertEqual(caught.exception.code, "model_error")


CONTRACT_FIELDS = {"analysis_id", "status", "explanation", "suggested_checks", "error_code",
                   "model", "model_version", "transfer_policy", "created_at"}


class ContractFieldsTest(unittest.TestCase):
    """#107 계약 4절의 결과 필드 (#122)."""

    def test_ok_result_has_contract_fields(self):
        result = analyze_anomaly(ANOMALY, analysis_id="eval-42", backend=FakeBackend(), config=CONFIG)
        self.assertTrue(CONTRACT_FIELDS <= set(result))
        self.assertEqual(result["analysis_id"], "eval-42")
        self.assertEqual(result["suggested_checks"], [])
        self.assertIsNone(result["error_code"])
        self.assertRegex(result["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertNotIn("error", result)  # 문장 대신 고정 코드만 남긴다

    def test_analysis_id_is_echoed_on_failure_and_skip(self):
        for backend in (UnavailableBackend(), BrokenBackend()):
            self.assertEqual(analyze_anomaly(ANOMALY, analysis_id=7, backend=backend, config=CONFIG)["analysis_id"], 7)
        skipped = analyze_anomaly({"status": "insufficient_data"}, analysis_id=7, config=CONFIG)
        self.assertEqual(skipped["analysis_id"], 7)

    def test_invalid_analysis_id_is_rejected(self):
        for bad in (True, 1.5, ["x"], {"id": 1}):
            with self.subTest(bad=bad):
                result = analyze_anomaly(ANOMALY, analysis_id=bad, backend=FakeBackend(), config=CONFIG)
                self.assertEqual((result["status"], result["error_code"]), ("error", "invalid_input"))
                self.assertIsNone(result["analysis_id"])

    def test_model_name_and_version_are_split(self):
        from ap_eye.model.backends.ollama import OllamaBackend
        backend = OllamaBackend(model="exaone3.5:2.4b")
        backend.generate = lambda system, user: "설명"
        result = analyze_anomaly(ANOMALY, backend=backend, config=CONFIG)
        self.assertEqual((result["model"], result["model_version"]), ("exaone3.5:2.4b", "unknown"))
        config = {**CONFIG, "model": "exaone3.5:2.4b", "model_version": "13644fc3d28e"}
        self.assertEqual(analyze_anomaly(ANOMALY, backend=backend, config=config)["model_version"], "13644fc3d28e")

    def test_other_model_does_not_inherit_configured_version(self):
        # 설정과 다른 모델을 주입하면(compare_models 등) 설정의 버전을 붙이지 않는다
        from ap_eye.model.backends.ollama import OllamaBackend
        backend = OllamaBackend(model="qwen2.5:3b")
        backend.generate = lambda system, user: "설명"
        config = {**CONFIG, "model": "exaone3.5:2.4b", "model_version": "13644fc3d28e"}
        result = analyze_anomaly(ANOMALY, backend=backend, config=config)
        self.assertEqual((result["model"], result["model_version"]), ("qwen2.5:3b", "unknown"))

    def test_undocumented_backend_code_falls_back_without_raising(self):
        class OddCode:
            name = "fake:odd"
            def __init__(self, error):
                self.error = error
            def generate(self, system, user):
                raise self.error
        cases = [(ModelUnavailable("x", code="rate_limited"), "unavailable", "model_unreachable"),
                 (ModelUnavailable("x", code="response_truncated"), "unavailable", "model_unreachable"),
                 (ModelResponseError("x", code="model_timeout"), "error", "backend_error")]
        for error, status, code in cases:
            with self.subTest(code=error.code):
                result = analyze_anomaly(ANOMALY, backend=OddCode(error), config=CONFIG)
                self.assertEqual((result["status"], result["error_code"]), (status, code))

    def test_alert_without_rule_numbers_is_skipped(self):
        # 알림은 있지만 보낼 관측값·기준값이 없으면 모델이 지어내므로 부르지 않는다
        backend = FakeBackend()
        result = analyze_anomaly({"anomalous": True, "signals": {}}, backend=backend, config=CONFIG)
        self.assertEqual((result["status"], result["error_code"]), ("skipped", "skipped_no_signals"))
        self.assertEqual(backend.calls, [])

    def test_config_errors_look_the_same_from_file_or_caller(self):
        # 설정 오류는 파일로 읽든 호출부가 직접 넘기든 같은 상태·코드로 남는다 (#121 리뷰)
        missing_model = {key: value for key, value in CONFIG.items() if key != "model"}
        no_scope = {key: value for key, value in CONFIG.items() if key != "data_scope"}
        broken = [missing_model, {**CONFIG, "endpoint": "http://model.example.invalid:11434"},
                  {**CONFIG, "data_scope": "full"}, {**CONFIG, "timeout_seconds": 0}, "not a config",
                  # 백엔드를 주입해도 설정은 다 갖춰야 한다 (#135 리뷰)
                  {"data_scope": "summary"}, {}, no_scope, {**CONFIG, "backend": "other"}]
        for config in broken:
            with self.subTest(config=config):
                backend = FakeBackend()
                result = analyze_anomaly(ANOMALY, backend=backend, config=config)
                self.assertEqual((result["status"], result["error_code"]), ("unavailable", "config_invalid"))
                self.assertIsNone(result["transfer_policy"])
                self.assertEqual(backend.calls, [])  # 모델을 부르지 않는다
        with patch("ap_eye.model.connector.load_config", side_effect=ValueError("bad file")):
            from_file = analyze_anomaly(ANOMALY, backend=FakeBackend())
        self.assertEqual((from_file["status"], from_file["error_code"]), ("unavailable", "config_invalid"))

    def test_bad_scope_in_passed_config_is_config_error(self):
        result = analyze_anomaly(ANOMALY, backend=FakeBackend(), config={**CONFIG, "data_scope": "full"})
        self.assertEqual((result["status"], result["error_code"]), ("unavailable", "config_invalid"))
        self.assertIsNone(result["transfer_policy"])  # 적용하지 않은 범위는 기록하지 않는다

    def test_http_errors_from_ollama_are_model_errors(self):
        import urllib.error
        from unittest.mock import MagicMock
        from ap_eye.model.backends.ollama import OllamaBackend
        for status, code in ((404, "model_error"), (500, "model_error"), (303, "model_unreachable")):
            with self.subTest(status=status):
                opener = MagicMock()
                opener.open.side_effect = urllib.error.HTTPError("http://127.0.0.1:11434/api/chat", status,
                                                                 "x", {}, None)
                with patch("urllib.request.build_opener", return_value=opener):
                    with self.assertRaises(ModelUnavailable) as caught:
                        OllamaBackend(model="test").generate("s", "u")
                self.assertEqual(caught.exception.code, code)

    def test_each_failure_has_a_fixed_code(self):
        cases = [
            (UnavailableBackend(), "unavailable", "model_unreachable"),
            (TimeoutBackend(), "unavailable", "model_timeout"),
            (TruncatedBackend(), "error", "response_truncated"),
            (EmptyBackend(), "error", "empty_response"),
            (BrokenBackend(), "error", "backend_error"),
        ]
        for backend, status, code in cases:
            with self.subTest(code=code):
                result = analyze_anomaly(ANOMALY, backend=backend, config=CONFIG)
                self.assertEqual((result["status"], result["error_code"]), (status, code))
                self.assertIsNone(result["explanation"])
                self.assertEqual(result["suggested_checks"], [])

    def test_skip_reasons_are_codes_matching_first_pass_status(self):
        for first_pass in ("insufficient_baseline", "insufficient_data", "disabled"):
            result = analyze_anomaly({"status": first_pass}, config=CONFIG)
            self.assertEqual((result["status"], result["error_code"]), ("skipped", f"skipped_{first_pass}"))
        quiet = {"status": "ok", "alert": False, "signals": {}}
        self.assertEqual(analyze_anomaly(quiet, config=CONFIG)["error_code"], "skipped_no_alert")

    def test_every_listed_code_is_documented(self):
        documented = {code for codes in ERROR_CODES.values() for code in codes}
        readme = (__import__("pathlib").Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
        for code in documented:
            self.assertIn(f"`{code}`", readme)

    def test_every_code_written_in_the_source_is_listed(self):
        # 코드에 직접 적힌 code="..."·"..." 반환값이 모두 ERROR_CODES에 있어야 한다
        import re
        from pathlib import Path
        listed = {code for codes in ERROR_CODES.values() for code in codes}
        model_dir = Path(__file__).resolve().parents[1] / "model"
        written = set()
        for path in (model_dir / "connector.py", model_dir / "backends" / "ollama.py"):
            text = path.read_text(encoding="utf-8")
            written |= set(re.findall(r'code="([a-z_]+)"', text))
            written |= set(re.findall(r'result\("[a-z]+", "([a-z_]+)"', text))
            written |= set(re.findall(r'"(skipped_[a-z_]+)"', text))
            written |= set(re.findall(r'_code\(reason, "[a-z]+", "([a-z_]+)"\)', text))
        written |= {f"skipped_{status}" for status in ("insufficient_baseline", "insufficient_data", "disabled")}
        self.assertTrue(written)
        self.assertEqual(written - listed, set())


if __name__ == "__main__":
    unittest.main()
