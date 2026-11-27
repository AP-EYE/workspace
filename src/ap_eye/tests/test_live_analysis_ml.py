import ast
import json
import math
import tempfile
import os
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from ap_eye.analyzers import ml_screening
from ap_eye.analyzers.contract import check_result
from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID
from ap_eye.ops import live_analysis, ml_models
from ap_eye.ops.live_analysis import build_ml_result
from ap_eye.inventory.store import connect
from ap_eye.tests import test_ops
from ap_eye.tests.sample_rules import fixed_rules as legacy_rules
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests.test_ops_integration import SPEC, gateway_log, real_gateway_body
from ap_eye.tests.test_ops_ml_models import BASE as MODELS, b64, make_bundle, upload_body


_ML_MODE_PATCH = None


def setUpModule():
    # These tests exercise the explicit per-request mode (window compatibility is the default; see test_ml_mode_policy).
    # Restored in tearDownModule (not addModuleCleanup: pytest does not run module cleanups), so no other module sees it.
    global _ML_MODE_PATCH
    from unittest.mock import patch as _patch
    _ML_MODE_PATCH = _patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})
    _ML_MODE_PATCH.start()


def tearDownModule():
    _ML_MODE_PATCH.stop()


API = "GET /api/users/{id}"


def window(**over):
    return {**{"api_id": API, "actor": "alice", "requests": 55, "distinct_ids": 50,
               "distinct_ratio": 0.9, "median_gap_seconds": 5.0, "error_ratio": 0.02}, **over}


def payload_status(conn):
    return conn.rows[-1][1]["ml_result"]["status"]


class BuildMlResultTest(unittest.TestCase):
    def test_ok_result_uses_placeholder_api_id_and_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = build_ml_result(window(), Path(tmp) / "m.joblib")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["api_id"], DEFAULT_API_ID)
        self.assertNotEqual(result["api_id"], API)
        self.assertIsNone(check_result(result, ml_screening.NAME, ml_screening.VERSION, DEFAULT_API_ID))

    def test_insufficient_data_skips_ml(self):
        with patch.object(live_analysis, "ensure_default_bundle") as ensure, \
                patch.object(ml_screening, "create_ml_analyzer") as create:
            self.assertEqual(build_ml_result(window(median_gap_seconds=None)), {"status": "insufficient_data"})
        ensure.assert_not_called()
        create.assert_not_called()

    def test_failure_becomes_error_status(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(ml_screening, "create_ml_analyzer", side_effect=RuntimeError("boom")), \
                self.assertLogs(live_analysis.logger, "ERROR"):
            result = build_ml_result(window(), Path(tmp) / "m.joblib")
        self.assertEqual(result, {"status": "error", "error": "RuntimeError: boom"})

    def test_bundle_failure_becomes_error_status(self):
        with patch.object(live_analysis, "ensure_default_bundle", side_effect=OSError("disk")), \
                self.assertLogs(live_analysis.logger, "ERROR"):
            self.assertEqual(build_ml_result(window(), Path("x"))["status"], "error")

    def test_no_top_level_ml_imports(self):
        tree = ast.parse(Path(live_analysis.__file__).read_text(encoding="utf-8"))
        names = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                names += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
                names += [f"{node.module}.{alias.name}" for alias in node.names]
        for name in names:
            for banned in ("pyod", "joblib", "skops", "ml_screening", "train_ml_screening", "ml_bundle", "ml_detectors"):
                self.assertNotIn(banned, name)


def named_snapshot(data: bytes, *, detector="iforest", api_id=DEFAULT_API_ID, model_id="mid-1", name="내 모델"):
    import hashlib
    payload = {"name": name, "detector_name": detector, "api_id": api_id, "bundle_b64": b64(data),
               "bundle_sha256": hashlib.sha256(data).hexdigest(), "environment": "observed"}
    return {"model_id": model_id, "revision": "rev", "model": payload}


class NamedModelResultTest(unittest.TestCase):
    """build_ml_result with a DB-active uploaded model (snapshot mocked; the real DB path is below)."""

    def run_named(self, snapshot, win=None, **kw):
        conn = type("Conn", (), {"transaction": lambda self: nullcontext()})()
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict("os.environ", {"AP_EYE_ML_DEFAULT_MODEL_PATH": str(Path(tmp) / "default.skops")}), \
                patch.object(ml_models, "read_active_snapshot", return_value=snapshot) as read:
            result = build_ml_result(win or window(), conn=conn, environment="observed", **kw)
            return result, read, (Path(tmp) / "default.skops").exists()

    def test_no_pointer_or_default_pointer_equals_the_placeholder_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            direct = build_ml_result(window(), Path(tmp) / "m.skops")
        for snapshot in (None, {"model_id": None, "revision": "r", "model": None}):
            result, read, default_file = self.run_named(snapshot)
            self.assertEqual(result, direct)
            self.assertTrue(default_file)  # bootstrap still creates the default file
            read.assert_called_once()

    def test_explicit_model_path_beats_the_database(self):
        conn = object()  # no transaction(): any DB access would fail
        with tempfile.TemporaryDirectory() as tmp:
            result = build_ml_result(window(), Path(tmp) / "m.skops", conn=conn)
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("model_id", result["detail"])

    def test_active_iforest_and_hbos_models_are_used_with_provenance(self):
        for detector in ("iforest", "hbos"):
            data = make_bundle(detector)
            result, _read, default_file = self.run_named(named_snapshot(data, detector=detector))
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["api_id"], DEFAULT_API_ID)
            self.assertEqual(result["detail"]["detector_name"], detector)
            self.assertEqual(result["detail"]["model_id"], "mid-1")
            self.assertEqual(result["detail"]["model_name"], "내 모델")
            self.assertEqual(result["detail"]["model_source"], "uploaded")
            self.assertEqual(len(result["detail"]["bundle_sha256"]), 64)
            self.assertFalse(default_file)  # no bootstrap when a named model is active
            self.assertIsNone(check_result(result, ml_screening.NAME, ml_screening.VERSION, DEFAULT_API_ID))

    def test_every_registry_detector_scores_a_real_four_feature_window_through_build_ml_result(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES
        for detector in DETECTOR_NAMES:
            with self.subTest(detector=detector):
                result, _read, default_file = self.run_named(named_snapshot(make_bundle(detector), detector=detector))
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(result["detail"]["detector_name"], detector)
                self.assertEqual(result["detail"]["model_id"], "mid-1")
                self.assertTrue(math.isfinite(result["score"]) and math.isfinite(result["threshold"]))
                self.assertFalse(default_file)
                self.assertIsNone(check_result(result, ml_screening.NAME, ml_screening.VERSION, DEFAULT_API_ID))

    def test_real_api_id_model_keeps_the_window_api_id_and_rejects_other_apis(self):
        data = make_bundle(api_id=API)
        ok, *_ = self.run_named(named_snapshot(data, api_id=API))
        self.assertEqual((ok["status"], ok["api_id"]), ("ok", API))
        other, *_ = self.run_named(named_snapshot(data, api_id=API), win=window(api_id="GET /api/orders/{id}"))
        self.assertEqual(other["status"], "unavailable")
        self.assertEqual(other["api_id"], "GET /api/orders/{id}")
        self.assertEqual(other["detail"]["model_id"], "mid-1")

    def test_dangling_or_corrupt_active_model_never_falls_back(self):
        dangling, _read, default_file = self.run_named({"model_id": "gone", "revision": "r", "model": None})
        self.assertEqual(dangling["status"], "error")
        self.assertFalse(default_file)
        snapshot = named_snapshot(make_bundle())
        snapshot["model"]["bundle_b64"] = b64(b"tampered")
        corrupt, *_ = self.run_named(snapshot)
        self.assertEqual(corrupt["status"], "error")
        self.assertEqual(corrupt["model_id"], "mid-1")

    def test_failures_become_error_status(self):
        with patch.object(ml_models, "read_active_snapshot", side_effect=RuntimeError("db down")), \
                self.assertLogs(live_analysis.logger, "ERROR"):
            conn = type("Conn", (), {"transaction": lambda self: nullcontext()})()
            self.assertEqual(build_ml_result(window(), conn=conn)["error"], "RuntimeError: db down")
        for failure in (ImportError("no skops"), ValueError("bad")):
            with patch.object(ml_screening, "create_ml_analyzer", side_effect=failure), \
                    self.assertLogs(live_analysis.logger, "ERROR"):
                result, *_ = self.run_named(named_snapshot(make_bundle()))
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["model_id"], "mid-1")

    def test_insufficient_data_never_touches_the_database(self):
        conn = object()
        self.assertEqual(build_ml_result(window(median_gap_seconds=None), conn=conn), {"status": "insufficient_data"})


class EvaluateImportPayloadTest(unittest.TestCase):
    def test_payload_has_result_and_ml_result(self):
        from ap_eye.tests.test_default_analyzer import event_batch
        from ap_eye.tests.sample_rules import fixed_rules

        class Connection:
            def __init__(self):
                self.rows = []

            def transaction(self):
                return nullcontext()

            def execute(self, statement, args):
                self.rows.append((statement, args[2].obj))
                return self

            def fetchone(self):
                return {"id": "saved"}

        batch = {**event_batch(), "environment": "test", "source_id": "s", "source_name": "fixture"}
        conn = Connection()
        real_evaluate = live_analysis.evaluate_events

        def clear_rule(*args, **kwargs):  # ML only runs after a valid rule clear
            observed, _decision, used = real_evaluate(*args, **kwargs)
            return observed, {"status": "ok", "alert": False, "decision": "normal", "signals": {}}, used

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(live_analysis, "evaluate_events", side_effect=clear_rule), \
                patch.object(ml_models, "read_active_snapshot", return_value=None) as snapshot, \
                patch.object(live_analysis, "enqueue") as enqueued, \
                patch.dict("os.environ", {"AP_EYE_ML_DEFAULT_MODEL_PATH": str(Path(tmp) / "m.joblib")}):
            live_analysis.evaluate_import(conn, "b", batch, "tester", fixed_rules(), None)
        # Per-request ML: this legacy batch has no request projection, so the window is explicitly unavailable
        # (never a clear) and no model lookup happens at all.
        snapshot.assert_not_called()
        self.assertTrue(conn.rows)
        statement, payload = conn.rows[-1]
        self.assertIn("result", payload)
        self.assertIn("ml_result", payload)
        self.assertIn("payload->'ml_result' IS DISTINCT FROM", statement)
        # The ml_result write and the stage2 job registration happen in the same
        # transaction (#176): a saved analysis must still trigger enqueue.
        enqueued.assert_called_once()


@unittest.skipUnless(database_up(), "separate PostgreSQL test database required")
class NamedModelDatabaseTest(unittest.TestCase):
    """Real *_test database: activation changes only ml_result for later evaluations."""
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def setUp(self):
        legacy = patch("ap_eye.ops.operations.load_rules", legacy_rules)
        legacy.start()
        self.addCleanup(legacy.stop)
        evaluate = live_analysis.evaluate_events
        def force_rule_clear(*args, **kwargs):
            observed, _decision, used = evaluate(*args, **kwargs)
            return observed, {'status': 'ok', 'alert': False, 'decision': 'normal', 'signals': {}}, used
        clear = patch.object(live_analysis, 'evaluate_events', side_effect=force_rule_clear)
        clear.start()
        self.addCleanup(clear.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict("os.environ", {"AP_EYE_ML_DEFAULT_MODEL_PATH": str(Path(self.tmp.name) / "default.skops")})
        env.start()
        self.addCleanup(env.stop)
        test_ops.OpsServerTests.setUp(self)
        self.admin = self.login("root")
        self.assertEqual(self.admin.post("/api/inputs/spec", json={"text": json.dumps(SPEC)}).status_code, 200)

    def import_log(self):
        response = self.admin.post("/api/inputs/gateway", json=real_gateway_body(gateway_log()))
        self.assertEqual(response.status_code, 200, response.text)

    def analyses(self):
        return [row["payload"] for row in self.admin.get("/api/operations").json()["analyses"]]

    def request_bundle(self, api_id="GET /api/records/{recordId}") -> bytes:
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        from ap_eye.tests.test_ml_request_unit import synthetic_training
        path = Path(self.tmp.name) / "request-model.skops"
        train_request_bundle(detector_name="iforest", api_id=api_id, requests=synthetic_training(api_id),
                             params={"contamination": 0.1, "random_state": 0, "n_estimators": 10}, output_path=path,
                             overwrite=True)
        return path.read_bytes()

    def upload_and_activate(self, detector="iforest", name="live"):
        body = upload_body(name=name, detector=detector, data=self.request_bundle())
        model = self.admin.post(MODELS, json=body).json()["model"]
        current = self.admin.get(MODELS).json()["active_revision"]
        activated = self.admin.post(f"{MODELS}/{model['id']}/activate", json={"active_revision": current})
        self.assertEqual(activated.status_code, 200, activated.text)
        return model

    @staticmethod
    def model_id(ml):
        return ml.get("model_id") or (ml.get("detail") or {}).get("model_id")

    def test_legacy_window_model_cannot_be_activated(self):
        model = self.admin.post(MODELS, json=upload_body(name="old-window")).json()["model"]
        current = self.admin.get(MODELS).json()["active_revision"]
        activated = self.admin.post(f"{MODELS}/{model['id']}/activate", json={"active_revision": current})
        self.assertEqual(activated.status_code, 400, activated.text)

    def test_activation_changes_only_ml_result_and_only_for_later_evaluations(self):
        self.import_log()
        before = self.analyses()
        self.assertTrue(before)
        # No active request model: per-request ML is unavailable (held), never a placeholder or a clear.
        placeholder = before[0]["ml_result"]
        self.assertEqual(placeholder["status"], "unavailable")
        self.assertIsNone(self.model_id(placeholder))
        self.assertNotEqual(before[0]["routing"].get("route"), "no_signal")
        # an uploaded but inactive model changes nothing
        self.admin.post(MODELS, json=upload_body(name="idle", data=self.request_bundle()))
        self.import_log()
        self.assertEqual(self.analyses(), before)
        model = self.upload_and_activate()
        self.assertEqual(self.analyses(), before)  # activation alone rewrites no past analysis
        self.import_log()
        after = self.analyses()
        self.assertEqual(len(after), len(before))
        for old, new in zip(before, after):
            self.assertEqual({k: old[k] for k in ("result", "rules_digest", "rules_revision", "input_digest", "state")},
                             {k: new[k] for k in ("result", "rules_digest", "rules_revision", "input_digest", "state")})
            self.assertEqual(self.model_id(new["ml_result"]), model["id"])
            self.assertTrue(new["revised"])
        # back to the default: no request model again, still unavailable (no placeholder fallback)
        revision = self.admin.get(MODELS).json()["active_revision"]
        self.assertEqual(self.admin.post(f"{MODELS}/default", json={"active_revision": revision}).status_code, 200)
        self.import_log()
        self.assertEqual(self.analyses()[0]["ml_result"], placeholder)

    def test_ml_failure_keeps_the_rule_result(self):
        self.upload_and_activate()
        with patch.object(live_analysis, "score_requests", side_effect=ImportError("no pyod")), \
                self.assertLogs(live_analysis.logger, "ERROR"):
            self.import_log()
        rows = self.analyses()
        self.assertTrue(rows)
        self.assertIn(rows[0]["result"]["status"], {"ok", "insufficient_data", "unavailable"})
        self.assertEqual(rows[0]["ml_result"]["status"], "error")
        self.assertIn("model_id", rows[0]["ml_result"])

    def test_dangling_pointer_is_an_error_not_a_fallback(self):
        model = self.upload_and_activate()
        with connect(DSN) as conn:
            conn.execute("DELETE FROM ops_records WHERE id=%s", (model["id"],))
        with self.assertLogs(live_analysis.logger, "ERROR"):
            self.import_log()
        self.assertEqual(self.analyses()[0]["ml_result"]["status"], "error")
        self.assertFalse((Path(self.tmp.name) / "default.skops").exists())

    def test_failed_model_lookup_leaves_the_outer_transaction_usable(self):
        context = {"environment": "observed"}

        def broken(conn, _context):
            conn.execute("SELECT * FROM table_that_does_not_exist")

        with connect(DSN) as conn:
            with conn.transaction():
                conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES ('sp-1','probe','t','{}')")
                with patch.object(ml_models, "read_active_snapshot", broken), self.assertLogs(live_analysis.logger, "ERROR"):
                    result = build_ml_result(window(), conn=conn, **context)
                self.assertEqual(result["status"], "error")
                conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES ('sp-2','probe','t','{}')")
            ids = {row["id"] for row in conn.execute("SELECT id FROM ops_records WHERE kind='probe'")}
        self.assertEqual(ids, {"sp-1", "sp-2"})


if __name__ == "__main__":
    unittest.main()
