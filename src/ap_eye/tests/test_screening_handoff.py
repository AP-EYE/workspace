"""#172 1차→2차 연결 테스트. 실제 모델·네트워크 없음: fake backend와 fake llama만 쓴다."""

import copy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.model import ModelResponseError, ModelUnavailable
from ap_eye.model.backends.local_gguf import LocalGGUFBackend
from ap_eye.screening.handoff import handoff

CONFIG = {"backend": "ollama", "model": "test-model", "endpoint": "http://localhost:11434",
          "timeout_seconds": 5, "data_scope": "summary"}


def first_stage(decision="suspect", status="ok", signals=None):
    return {"status": status, "decision": decision, "score": 0.91, "threshold": 0.5,
            "signals": signals if signals is not None else {
                "many_objects": {"matched": True, "observed": {"distinct_ids": 20},
                                 "limits": {"distinct_ids_high": 6}}}}


class FakeBackend:
    name = model = "fake:test"

    def __init__(self, text="distinct_ids가 기준보다 높습니다.", error=None):
        self.text, self.error, self.calls = text, error, []

    def generate(self, system, user):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return self.text


class HandoffTest(unittest.TestCase):
    def run_handoff(self, stage, backend=None, **kw):
        backend = backend or FakeBackend()
        return handoff(stage, backend=backend, config=CONFIG, **kw), backend

    def test_normal_never_calls_model(self):
        out, backend = self.run_handoff(first_stage("normal"))
        self.assertEqual(backend.calls, [])
        self.assertEqual((out["model_calls"], out["ai_explanation"], out["first_stage_state"]), (0, None, "normal"))

    def test_unavailable_error_invalid_first_stage_skip_model_and_keep_state(self):
        for stage, state in [(first_stage(status="unavailable", decision=None), "unavailable"),
                             (first_stage(status="error", decision=None), "error"),
                             ({"status": "ok", "decision": "weird"}, "invalid"), (None, "invalid")]:
            out, backend = self.run_handoff(stage)
            self.assertEqual((backend.calls, out["first_stage_state"], out["first_stage"]), ([], state, stage))

    def test_suspect_and_insufficient_send_numeric_summary(self):
        for decision in ("suspect", "insufficient"):
            out, backend = self.run_handoff(first_stage(decision), analysis_id=7)
            self.assertEqual(len(backend.calls), 1)
            self.assertIn("distinct_ids=20", backend.calls[0][1])
            self.assertEqual((out["ai_explanation"]["status"], out["analysis_id"], out["model_calls"]), ("ok", 7, 1))
            self.assertEqual(out["first_stage_state"], decision)

    def test_insufficient_without_numeric_signals_skips_model(self):
        stage = first_stage("insufficient", signals={"many_objects": {"matched": True, "observed": {"distinct_ids": "x"}}})
        out, backend = self.run_handoff(stage)
        self.assertEqual((backend.calls, out["ai_explanation"]["error_code"]), ([], "skipped_no_signals"))

    def test_model_failure_keeps_first_stage_and_judgment(self):
        stage = first_stage()
        for error, status in [(ModelUnavailable("down"), "unavailable"), (RuntimeError("boom"), "error"),
                              (ModelResponseError("cut", code="response_truncated"), "error")]:
            out, _ = self.run_handoff(stage, FakeBackend(error=error))
            self.assertEqual((out["ai_explanation"]["status"], out["first_stage"], out["model_calls"]), (status, stage, 1))
            self.assertEqual(out["judgment"]["verdict"], "보류")

    def test_no_backend_means_unavailable_not_ollama_fallback(self):
        with patch("ap_eye.model.backends.ollama.OllamaBackend") as ollama:
            out = handoff(first_stage(), config=CONFIG)
        ollama.assert_not_called()
        self.assertEqual((out["ai_explanation"]["status"], out["ai_explanation"]["error_code"], out["model_calls"]),
                         ("unavailable", "config_invalid", 0))

    def test_judgment_is_provisional_and_separate(self):
        out, _ = self.run_handoff(first_stage())
        self.assertEqual({k: v for k, v in out["judgment"].items() if k != "meaning"},
                         {"verdict": "보류", "confidence": None, "evidence_refs": []})
        self.assertNotIn("verdict", out["ai_explanation"])
        self.assertNotIn("judgment", out["ai_explanation"])

    def test_input_not_mutated(self):
        stage = first_stage()
        before = copy.deepcopy(stage)
        self.run_handoff(stage)
        self.assertEqual(stage, before)

    def test_raw_collector_fields_never_reach_model(self):
        secret = "Bearer-SECRET-TOKEN"
        stage = first_stage(signals={
            "many_objects": {"matched": True, "api_id": "GET /api/users/{id}", "actor": "alice",
                             "headers": {"Authorization": secret}, "body": {"email": "a@b.c"},
                             "observed": {"distinct_ids": 20, "actor_name": "alice", "bad name": 1,
                                          "note": secret, "nan": float("nan")},
                             "limits": {"distinct_ids_high": 6}},
            "unsafe rule name": {"matched": True, "observed": {"requests": 5}, "limits": {}},
            "burst": {"matched": False, "observed": {"requests": 9}, "limits": {}}})
        stage.update({"headers": {"Authorization": secret}, "actor": "alice", "api_id": "GET /api/users/{id}",
                      "request_body": "pw=hunter2"})
        out, backend = self.run_handoff(stage)
        sent = "\n".join(backend.calls[0])
        for leaked in (secret, "alice", "/api/users", "a@b.c", "hunter2", "Authorization", "unsafe rule", "bad name",
                       "nan", "burst", "0.91"):
            self.assertNotIn(leaked, sent)
        self.assertIn("distinct_ids=20", sent)
        self.assertEqual(out["first_stage"]["actor"], "alice")  # 보존은 하되 전송은 안 한다


class FakeLlama:
    created = []

    def __init__(self, **kwargs):
        self.kwargs, self.closed, self.calls = kwargs, False, []
        self.reply = {"choices": [{"finish_reason": "stop", "message": {"content": "<think>\n\n</think>\n설명입니다."}}]}
        FakeLlama.created.append(self)

    def create_chat_completion(self, **kwargs):
        self.calls.append(kwargs)
        return self.reply

    def close(self):
        self.closed = True


class LocalGGUFBackendTest(unittest.TestCase):
    def setUp(self):
        FakeLlama.created = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tiny.gguf"
        self.path.write_bytes(b"GGUF")

    def backend(self, **kw):
        return LocalGGUFBackend(self.path, llama_factory=FakeLlama, **kw)

    def test_generate_cpu_only_strips_think_and_closes(self):
        backend = self.backend(max_tokens=120)
        self.assertEqual((backend.name, backend.model), ("local-gguf:tiny", "tiny"))
        self.assertEqual(backend.generate("sys", "user"), "설명입니다.")
        llm = FakeLlama.created[0]
        self.assertEqual((llm.kwargs["n_gpu_layers"], llm.kwargs["model_path"]), (0, str(self.path)))
        self.assertEqual(llm.calls[0]["max_tokens"], 120)
        backend.generate("sys", "user")
        self.assertEqual(len(FakeLlama.created), 1)  # 한 번만 읽는다
        backend.close()
        backend.close()
        self.assertTrue(llm.closed)
        with self.assertRaises(ModelUnavailable):
            backend.generate("sys", "user")

    def test_length_finish_reason_is_truncated_error(self):
        backend = self.backend()
        backend.generate("s", "u")
        FakeLlama.created[0].reply["choices"][0]["finish_reason"] = "length"
        with self.assertRaises(ModelResponseError) as caught:
            backend.generate("s", "u")
        self.assertEqual(caught.exception.code, "response_truncated")

    def test_bad_reply_and_load_failures_are_unavailable(self):
        backend = self.backend()
        backend.generate("s", "u")
        FakeLlama.created[0].reply = {"nope": 1}
        with self.assertRaises(ModelUnavailable) as caught:
            backend.generate("s", "u")
        self.assertEqual(caught.exception.code, "invalid_model_response")
        missing = LocalGGUFBackend(self.path.with_name("none.gguf"), llama_factory=FakeLlama)
        with self.assertRaises(ModelUnavailable):
            missing.generate("s", "u")
        self.assertEqual(len(FakeLlama.created), 1)

    def test_import_error_has_no_fallback(self):
        with patch.dict(sys.modules, {"llama_cpp": None}), self.assertRaises(ModelUnavailable):
            LocalGGUFBackend(self.path).generate("s", "u")

    def test_real_import_path_uses_llama_with_path_only(self):
        fake_module = types.SimpleNamespace(Llama=FakeLlama)
        with patch.dict(sys.modules, {"llama_cpp": fake_module}):
            LocalGGUFBackend(self.path).generate("s", "u")
        self.assertEqual(FakeLlama.created[0].kwargs["model_path"], str(self.path))

    def test_rejects_non_local_or_non_gguf_paths_and_bad_limits(self):
        for bad in ("http://localhost:11434/m.gguf", "model.bin"):
            with self.assertRaises(ValueError):
                LocalGGUFBackend(bad)
        for tokens in (0, 601, True, 1.5):
            with self.assertRaises(ValueError):
                LocalGGUFBackend(self.path, max_tokens=tokens)

    def test_handoff_with_gguf_backend_maps_truncation_to_error(self):
        backend = self.backend()
        backend.generate("s", "u")
        FakeLlama.created[0].reply["choices"][0]["finish_reason"] = "length"
        out = handoff(first_stage(), backend=backend, config=CONFIG)
        self.assertEqual((out["ai_explanation"]["status"], out["ai_explanation"]["error_code"]),
                         ("error", "response_truncated"))
        self.assertEqual(out["first_stage"]["decision"], "suspect")


if __name__ == "__main__":
    unittest.main()
