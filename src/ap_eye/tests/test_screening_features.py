"""Common feature privacy, missing-data and temporal leakage regressions."""
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ap_eye.collector.gateway import to_event
from ap_eye.screening.features import (Reference, WARMUP_SECONDS, collector_events, response_object_count,
                                       window, stamp)
from ap_eye.screening.analyzers import Rules, StandardizedDistance, IsolationForest, SemIf, run
from ap_eye.research.screening_compare import fixture
from ap_eye.screening.handoff import handoff
from ap_eye.screening.pipeline import screen
from ap_eye.model.backends.local_gguf import LocalGGUFBackend


class SharedFixture:
    @classmethod
    def setUpClass(cls):
        cls.events, cls.training, cls.calibration, cls.cases, cls.provenance = fixture()

    def setUp(self):
        self.reference = Reference(self.training, self.calibration)


class FeatureTests(SharedFixture, unittest.TestCase):
    def test_only_safe_collector_projection_is_retained(self):
        record = {"time": "2026-11-14T00:00:00Z", "method": "GET", "path": "/records/42", "status": 200,
                  "query": "token=do-not-store-query", "client": "192.0.2.12", "duration_ms": 10,
                  "request": {"headers": {"authorization": "do-not-store-credential"},
                              "body": {"bytes": 7, "content": "do-not-store-body"}},
                  "response": {"body": {"bytes": 300, "content": "do-not-store-response"}}}
        events = collector_events([to_event(record)], pseudonym_key=b"private-test-key-only-123456")
        self.assertNotIn("do-not-store", json.dumps(events))
        self.assertNotIn("192.0.2.12", json.dumps(events))
        self.assertNotEqual(events[0]["record_id"], "42")
        self.assertEqual(events[0]["api_id"], "GET /records/{id}")
        self.assertEqual(events[0]["response_body_bytes"], 300)

    def test_anonymous_identity_is_not_fabricated(self):
        item = to_event({"time": "2026-11-14T00:00:00Z", "method": "GET", "path": "/a/1", "status": 200})
        row = collector_events([item], pseudonym_key=b"test-key-1234567890")[0]
        self.assertIsNone(row["actor"])
        with self.assertRaises(ValueError):
            window([row], api_id=row["api_id"], actor=None, start=row["timestamp"], seconds=60,
                   coverage_start=row["timestamp"], coverage_end="2026-11-14T00:01:00Z")

    def test_half_open_window_ignores_future_other_actor_and_other_api(self):
        row = self.events[0]
        begin = self.training[0]["start"]
        boundary = (stamp(begin) + timedelta(seconds=60)).isoformat()
        events = [{**row, "timestamp": begin}, {**row, "timestamp": boundary},
                  {**row, "timestamp": begin, "actor": "other"},
                  {**row, "timestamp": begin, "api_id": "GET /other"}]
        result = window(events, api_id=row["api_id"], actor=row["actor"], start=begin, seconds=60,
                        coverage_start=begin, coverage_end=boundary)
        self.assertEqual(result["requests"], 1)
        self.assertEqual(result["values"]["requests_per_second"], 1 / 60)
        self.assertEqual(result["values"]["median_gap_seconds"], -1)

    def test_one_missing_response_size_does_not_become_partial_average(self):
        rows = copy.deepcopy(self.events[:2])
        rows[1]["response_body_bytes"] = None
        result = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=self.training[0]["start"],
                        seconds=60, **self.provenance["coverage"])
        self.assertEqual(result["values"]["response_bytes_mean"], -1)
        self.assertIn("response_bytes_mean", result["missing"])
        self.assertEqual(result["values"]["response_object_sum"], -1)

    def test_invalid_and_boolean_response_sizes_are_missing(self):
        for value in (True, -1, float("inf"), "300"):
            rows = [{**self.events[0], "status": 200, "response_body_bytes": value}]
            result = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=self.training[0]["start"],
                            seconds=60, **self.provenance["coverage"])
            self.assertEqual(result["values"]["response_bytes_mean"], -1)
            self.assertEqual(result["values"]["response_bytes_max"], -1)
            self.assertEqual(result["values"]["response_bytes_sum"], -1)

    def test_draft174_uses_actual_minimum_maximum_and_404_count(self):
        rows = [dict(self.events[0], timestamp=(stamp(self.training[0]["start"]) + timedelta(seconds=t)).isoformat(),
                     status=status, response_body_bytes=size)
                for t, status, size in ((0, 200, 600), (3, 404, 60000), (10, 404, 600))]
        values = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=self.training[0]["start"],
                        seconds=60, **self.provenance["coverage"])["values"]
        self.assertEqual(values["request_count"], 3)
        self.assertEqual(values["min_gap_seconds"], 3)
        self.assertEqual(values["median_gap_seconds"], 5)
        # #174: response size counts 2xx responses only; the two 404 pages are not received data.
        self.assertEqual(values["response_bytes_max"], 600)
        self.assertEqual(values["response_bytes_mean"], 600)
        self.assertEqual(values["response_bytes_sum"], 600)
        self.assertEqual(values["not_found_ratio"], 2 / 3)

    def test_partial_response_capture_does_not_claim_a_complete_maximum(self):
        rows = [dict(self.events[0], status=200, response_body_bytes=size) for size in (60000, None)]
        result = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=self.training[0]["start"],
                        seconds=60, **self.provenance["coverage"])
        self.assertEqual(result["values"]["response_bytes_max"], -1)
        self.assertIn("response_bytes_max", result["missing"])

    def test_unknown_capture_coverage_is_not_assumed_complete(self):
        with self.assertRaises(ValueError):
            window(self.events, api_id=self.events[0]["api_id"], actor=self.events[0]["actor"],
                   start=self.training[0]["start"], seconds=60,
                   coverage_start=self.training[0]["end"], coverage_end=self.training[-1]["end"])

    def test_overlapping_and_reversed_reference_windows_are_rejected(self):
        for training in (list(reversed(self.training)), [self.training[0]] * 16):
            with self.assertRaises(ValueError):
                Reference(training, self.calibration)

    def test_evaluation_before_calibration_end_is_rejected(self):
        with self.assertRaises(ValueError):
            self.reference.frame(self.training[0], case_id="future-leak")

    def test_frame_reference_cannot_be_swapped_after_model_fit(self):
        frame = self.reference.frame(self.cases[0][1], case_id="changed")
        frame["baseline_windows"][0][0] = 100000
        result = Rules(self.reference).predict(frame)
        self.assertEqual(result["status"], "error")

    def test_feature_availability_is_frozen_before_evaluation(self):
        self.assertIn("response_bytes_mean", self.reference.features)
        frame = self.reference.frame(self.cases[-2][1], case_id="missing")
        self.assertIn("response_bytes_mean", frame["features"])
        self.assertEqual(frame["observed_window"][frame["features"].index("response_bytes_mean")], -1)
        self.assertEqual(Rules(self.reference).predict(frame)["status"], "unavailable")

    def test_missing_is_minus_one_never_null_and_never_a_real_value(self):
        missing = copy.deepcopy(self.cases[-2][1])
        name = "response_bytes_mean"
        self.assertEqual(missing["values"][name], -1)
        self.assertTrue(missing["missing"][name])
        self.assertTrue(all(value is not None for value in missing["values"].values()))
        for bad in (None, -2):
            broken = copy.deepcopy(missing)
            broken["values"][name] = bad
            with self.assertRaises(ValueError):
                self.reference.frame(broken, case_id="bad")
        reasonless = copy.deepcopy(missing)
        reasonless["missing"].pop(name)
        with self.assertRaises(ValueError):
            self.reference.frame(reasonless, case_id="no-reason")
        poisoned = copy.deepcopy(self.training)
        poisoned[0]["values"][name], poisoned[0]["missing"][name] = -1, "not_collected_or_invalid"
        self.assertNotIn(name, Reference(poisoned, self.calibration).features)

    def test_train_rows_are_defensively_copied(self):
        training = copy.deepcopy(self.training)
        reference = Reference(training, self.calibration)
        training[0]["values"]["requests_per_second"] = 999
        self.assertNotEqual(reference.training[0]["values"]["requests_per_second"], 999)

    def test_fit_rows_and_frame_follow_reference_order_not_dictionary_order(self):
        training, calibration, observed = copy.deepcopy((self.training, self.calibration, self.cases[0][1]))
        for item in [*training, *calibration, observed]:
            item["values"] = dict(reversed(item["values"].items()))
        reference = Reference(training, calibration)
        rows, held_out = reference.fit_rows()
        frame = reference.frame(observed, case_id="reordered")
        names = self.reference.features
        self.assertEqual(rows, [[item["values"][name] for name in names] for item in self.training])
        self.assertEqual(held_out, [[item["values"][name] for name in names] for item in self.calibration])
        self.assertEqual(frame["baseline_windows"], rows)
        self.assertEqual(frame["observed_window"], [observed["values"][name] for name in names])
        rows[0][0] = -1
        reference.check_frame(frame)


class AnalyzerTests(SharedFixture, unittest.TestCase):
    def test_local_backend_rejects_unc_and_invalid_resource_settings(self):
        for path in (r"\\server\share\model.gguf", "//server/share/model.gguf"):
            with self.assertRaises(ValueError):
                LocalGGUFBackend(path)
        for settings in ({"n_threads": True}, {"n_ctx": 0}, {"temperature": float("nan")}):
            with self.assertRaises(ValueError):
                LocalGGUFBackend("local.gguf", **settings)

    def test_selector_runs_only_the_chosen_first_stage(self):
        class Counting:
            def __init__(self):
                self.calls = 0
            def predict(self, frame):
                self.calls += 1
                return {"status": "ok", "decision": "normal"}
        stages = {"rules": Counting(), "ml": Counting(), "semif": Counting()}
        frame = self.reference.frame(self.cases[0][1], case_id="selected-only")
        result = screen(frame, stages, selected="ml")
        self.assertEqual([stages[key].calls for key in stages], [0, 1, 0])
        self.assertEqual(result["model_calls"], 0)
        self.assertIsNone(result["judgment"])  # no 2nd-stage call is not an LLM hold decision

    def test_statistical_model_fit_and_threshold_ignore_evaluation_values(self):
        model = StandardizedDistance(self.reference)
        self.assertIsNotNone(model.scaler)
        means, threshold = model.scaler.mean_.copy(), model.threshold
        result = model.predict(self.reference.frame(self.cases[2][1], case_id="response"))
        self.assertEqual(result["status"], "ok")
        self.assertTrue((means == model.scaler.mean_).all())
        self.assertEqual(threshold, model.threshold)
        self.assertEqual(int(model.scaler.n_samples_seen_), len(self.training))

    def test_isolation_forest_seed_is_reproducible(self):
        frame = self.reference.frame(self.cases[1][1], case_id="burst")
        a, b = IsolationForest(self.reference), IsolationForest(self.reference)
        self.assertEqual(a.predict(frame)["score"], b.predict(frame)["score"])
        self.assertEqual(a.threshold, b.threshold)

    def test_fitted_models_keep_calibration_boundary_and_result_details(self):
        forest = IsolationForest(self.reference)
        distance = StandardizedDistance(self.reference)
        for model, method, metric, extra in (
            (forest, "IsolationForest", "score", {"random_state": 172}),
            (distance, "maximum absolute learned standardized distance", "distance",
             {"mean": distance.scaler.mean_.tolist(), "scale": distance.scaler.scale_.tolist()}),
        ):
            with self.subTest(model=model.name):
                results = []
                for item in self.calibration:
                    row = [item["values"][name] for name in self.reference.features]
                    results.append(model.evaluate({"api_id": item["api_id"], "observed_window": row}))
                boundary = max(results, key=lambda result: result["score"])
                self.assertEqual(boundary["score"], boundary["threshold"])
                self.assertFalse(boundary["anomalous"])
                self.assertEqual(boundary["detail"], {
                    "method": method, "library": model.library_version, **extra,
                    "training_windows": len(self.training), "calibration_windows": len(self.calibration),
                    "threshold_method": f"max held-out normal calibration {metric}; provisional",
                })

    def test_same_frame_reaches_rules_ml_and_semif_without_expectations(self):
        frame = self.reference.frame(self.cases[1][1], case_id="burst")
        rows = []
        def score(row):
            rows.append(row)
            return {"option_ids": ["insufficient", "normal", "suspect"], "probabilities": [.1, .1, .8]}
        result = run(frame, {"rules": Rules(self.reference), "ml": StandardizedDistance(self.reference),
                             "semif": SemIf(self.reference, scorer=score)}, selected="semif")
        self.assertEqual(result["first_stage"]["decision"], "suspect")
        self.assertEqual(len({r["reference_id"] for r in result["comparison"].values()}), 1)
        self.assertEqual(len(rows), 1)
        self.assertNotIn("authored_expectation", json.dumps(rows))

    def test_malformed_semif_scores_do_not_stop_other_methods(self):
        frame = self.reference.frame(self.cases[0][1], case_id="normal")
        result = run(frame, {"rules": Rules(self.reference),
                             "semif": SemIf(self.reference, scorer=lambda _: {"probabilities": [float("nan"), 0, 0]})},
                     selected="rules")
        self.assertEqual(result["comparison"]["semif"]["status"], "error")
        self.assertEqual(result["first_stage"]["status"], "ok")

    def test_missing_input_never_becomes_normal_or_calls_semif(self):
        calls = []
        frame = self.reference.frame(self.cases[-2][1], case_id="missing")
        result = SemIf(self.reference, scorer=lambda row: calls.append(row)).predict(frame)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["decision"], "insufficient")
        self.assertEqual(calls, [])

    def test_real_handoff_preserves_numeric_gate_and_separates_judgment(self):
        class Backend:
            name = model = "fake-test-only"
            def __init__(self):
                self.calls = []
            def generate(self, system, user):
                self.calls.append(user)
                return "숫자 요약을 확인했습니다. 추가 검토가 필요합니다."
        model, backend = Rules(self.reference), Backend()
        normal = model.predict(self.reference.frame(self.cases[0][1], case_id="normal"))
        self.assertEqual(handoff(normal, backend=backend)["model_calls"], 0)
        candidate = model.predict(self.reference.frame(self.cases[1][1], case_id="burst"))
        result = handoff(candidate, backend=backend)
        self.assertEqual(result["model_calls"], 1)
        self.assertEqual(result["ai_explanation"]["status"], "ok")
        self.assertEqual(result["judgment"]["verdict"], "보류")
        self.assertEqual(result["first_stage"], candidate)


class Draft174FeatureTests(SharedFixture, unittest.TestCase):
    """#174 names and rules on top of the shared #172 window function."""

    def rows(self, specs):
        begin = stamp(self.training[0]["start"])
        return [dict(self.events[0], timestamp=(begin + timedelta(seconds=t)).isoformat(), status=status,
                     response_body_bytes=size, response_object_count=objects)
                for t, status, size, objects in specs]

    def values(self, rows):
        return window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=self.training[0]["start"],
                      seconds=60, **self.provenance["coverage"])

    def test_error_ratios_do_not_overlap(self):
        rows = self.rows([(0, 200, 10, 1), (1, 401, 10, 1), (2, 403, 10, 1), (3, 404, 10, 1),
                          (4, 400, 10, 1), (5, 429, 10, 1), (6, 500, 10, 1), (7, 503, 10, 1)])
        values = self.values(rows)["values"]
        self.assertEqual(values["auth_failure_ratio"], 2 / 8)
        self.assertEqual(values["not_found_ratio"], 1 / 8)
        self.assertEqual(values["other_error_ratio"], 4 / 8)

    def test_window_without_2xx_received_nothing(self):
        result = self.values(self.rows([(0, 403, 349, None), (1, 404, 330, None)]))
        for name in ("response_bytes_mean", "response_bytes_max", "response_bytes_sum", "response_object_sum"):
            self.assertEqual(result["values"][name], 0)
            self.assertNotIn(name, result["missing"])

    def test_unknown_2xx_object_count_is_missing_not_zero(self):
        result = self.values(self.rows([(0, 200, 52, 1), (1, 200, 51, None)]))
        self.assertEqual(result["values"]["response_object_sum"], -1)
        self.assertEqual(result["missing"]["response_object_sum"], "object_count_unknown")
        self.assertEqual(result["values"]["response_bytes_sum"], 103)

    def test_object_count_reads_only_fully_logged_json(self):
        def event(content, logged="full"):
            body = {"bytes": 10, "logged": logged}
            if content is not None:
                body["content"] = content
            return to_event({"time": "2026-11-14T00:00:00Z", "method": "GET", "path": "/a/1", "status": 200,
                             "request": {"headers": {"authorization": "hmac:test"}},
                             "response": {"headers": {"content-type": "application/json"}, "body": body}})
        rows = collector_events([event([{"id": 1}, {"id": 2}, {"id": 3}]), event({"id": 1}),
                                 event(None, "skipped"), event(None, "withheld")], pseudonym_key=b"test-key-1234567890")
        self.assertEqual([row["response_object_count"] for row in rows], [3, 1, None, None])
        self.assertNotIn('"id"', json.dumps(rows))

    def test_object_count_is_unknown_for_scalar_or_absent_json(self):
        """Fully logged bodies that are not an array or object, or lack content, are unknown (not 0 or 1)."""
        for content in (5, "text", None, True, False):
            self.assertIsNone(response_object_count({"response": {"logged": "full", "content": content}}))
        self.assertIsNone(response_object_count({"response": {"logged": "full"}}))
        self.assertIsNone(response_object_count({"response": None}))
        self.assertIsNone(response_object_count({}))

    def test_repository_gateway_sample_matches_feature_draft_example(self):
        """#174 check with the repository gateway sample (docs/research/2026-11-15-api-request-features, section 5)."""
        lines = (Path(__file__).parent / "data" / "gateway_access.jsonl").read_text(encoding="utf-8").splitlines()
        events = collector_events([to_event(json.loads(line)) for line in lines], pseudonym_key=b"test-key-1234567890")
        target = next(e for e in events if e["api_id"] == "GET /api/records/{id}" and e["status"] == 403)
        values = window(events, api_id=target["api_id"], actor=target["actor"], start="2026-10-30T06:00:00+00:00",
                        seconds=300, coverage_start="2026-10-30T06:00:00+00:00",
                        coverage_end="2026-10-30T06:05:00+00:00")["values"]
        self.assertEqual(values["request_count"], 4)
        self.assertEqual(values["distinct_object_count"], 4)
        self.assertEqual(values["min_gap_seconds"], 0)
        self.assertEqual(values["auth_failure_ratio"], 0.25)
        self.assertEqual(values["not_found_ratio"], 0.25)
        self.assertEqual(values["other_error_ratio"], 0)
        # 2xx only: 52 + 51 bytes; the 403/404 HTML pages (349, 330 bytes) are excluded.
        self.assertEqual(values["response_bytes_max"], 52)
        self.assertEqual(values["response_bytes_sum"], 103)
        self.assertEqual(values["response_object_sum"], 2)


class OriginFeatureTests(SharedFixture, unittest.TestCase):
    """#188 request origin: IP·UA fingerprints and kinds, never raw values."""

    def record(self, seconds, ip, ip_kind, ua, ua_kind, token="hmac:alice-token"):
        return to_event({"time": f"2026-11-20T00:00:{seconds:02d}Z", "method": "GET", "path": "/a/1", "status": 200,
                         "client": {"ip": ip, "ip_kind": ip_kind, "ua": ua, "ua_kind": ua_kind},
                         "request": {"headers": {"authorization": token}}})

    def values(self, records):
        rows = collector_events(records, pseudonym_key=b"test-key-1234567890")
        return rows, window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start="2026-11-20T00:00:00Z",
                            seconds=60, coverage_start="2026-11-20T00:00:00Z", coverage_end="2026-11-20T00:01:00Z")

    def test_one_actor_from_several_ips_and_tools(self):
        rows, result = self.values([
            self.record(0, "hmac:ip-a", "private", "hmac:chrome", "browser"),
            self.record(1, "hmac:ip-b", "private", "hmac:chrome", "browser"),
            self.record(2, "hmac:ip-b", "private", "hmac:curl", "tool"),
            self.record(3, "hmac:ip-c", "public", None, "none")])
        values = result["values"]
        self.assertEqual(values["ip_distinct_count"], 3)
        self.assertEqual(values["ua_distinct_count"], 3)  # chrome, curl, no User-Agent
        self.assertEqual(values["ua_automation_ratio"], 2 / 4)
        self.assertEqual(values["ip_reputation"], -1)
        # Gateway fingerprints are pseudonymized again, like the actor; kinds stay readable.
        self.assertNotIn("hmac:ip-a", json.dumps(rows))
        self.assertEqual([row["ip_kind"] for row in rows], ["private", "private", "private", "public"])

    def test_one_unknown_origin_makes_the_feature_missing(self):
        _, result = self.values([self.record(0, "hmac:ip-a", "private", "hmac:chrome", "browser"),
                                 self.record(1, "***", "private", "***", "browser")])
        for name in ("ip_distinct_count", "ua_distinct_count"):
            self.assertEqual(result["values"][name], -1)
            self.assertEqual(result["missing"][name], "origin_not_collected")
        self.assertEqual(result["values"]["ua_automation_ratio"], 0)  # kinds are known without a key

    def test_unknown_ua_kind_makes_only_the_ratio_missing(self):
        """#190 review: a kind added to origin.js but not to the collector list is unknown, not a failure."""
        _, result = self.values([self.record(0, "hmac:ip-a", "private", "hmac:chrome", "browser"),
                                 self.record(1, "hmac:ip-a", "private", "hmac:new", "robot")])
        self.assertEqual(result["values"]["ua_automation_ratio"], -1)
        self.assertEqual(result["values"]["ua_distinct_count"], 2)  # fingerprints are still known
        self.assertEqual(result["missing"]["ua_automation_ratio"], "origin_kind_unknown")

    def test_logs_before_188_have_no_origin_features(self):
        lines = (Path(__file__).parent / "data" / "gateway_access.jsonl").read_text(encoding="utf-8").splitlines()
        events = collector_events([to_event(json.loads(line)) for line in lines], pseudonym_key=b"test-key-1234567890")
        target = next(e for e in events if e["actor"])
        result = window(events, api_id=target["api_id"], actor=target["actor"], start="2026-10-30T06:00:00+00:00",
                        seconds=300, coverage_start="2026-10-30T06:00:00+00:00",
                        coverage_end="2026-10-30T06:05:00+00:00")
        for name in ("ip_distinct_count", "ua_distinct_count", "ua_automation_ratio"):
            self.assertEqual((result["values"][name], result["missing"][name]), (-1, "origin_not_collected"))


class SequentialObjectTests(unittest.TestCase):
    """#189: a 1/0/-1 enumeration flag per request, never the numbers or steps themselves."""

    def events(self, ids, *, actor="hmac:alice", path="/api/memos/{}", start=0):
        records = [to_event({"time": f"2026-11-20T00:00:{start + i:02d}Z", "method": "GET",
                             "path": path.format(value), "status": 200,
                             "request": {"headers": {"authorization": actor} if actor else {}}})
                   for i, value in enumerate(ids)]
        return records

    def ratio(self, ids, **kwargs):
        rows = collector_events(self.events(ids, **kwargs), pseudonym_key=b"test-key-1234567890")
        result = window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start="2026-11-20T00:00:00Z",
                        seconds=60, coverage_start="2026-11-20T00:00:00Z", coverage_end="2026-11-20T00:01:00Z")
        return rows, result

    def at(self, pairs, actor="hmac:alice"):
        """Events from (seconds after 00:00, object number) pairs, for tests that need real time gaps."""
        base = datetime(2026, 11, 20, tzinfo=timezone.utc)
        return [to_event({"time": (base + timedelta(seconds=t)).isoformat(), "method": "GET",
                          "path": f"/api/memos/{n}", "status": 200,
                          "request": {"headers": {"authorization": actor}}}) for t, n in pairs]

    def test_revisit_in_the_middle_keeps_the_stride(self):
        """#191 review (h34hg0 F1): revisiting 4 must not reset the stride of 2, so 8 still counts."""
        rows, _ = self.ratio([2, 4, 6, 4, 8])
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 0, 1, 0, 1])

    def test_too_few_steps_is_missing_not_one(self):
        """#191 review (J4EH00N): a normal user opening memo 5 then 6 must not read as 1.0."""
        _, result = self.ratio([5, 6])
        self.assertEqual(result["values"]["sequential_object_ratio"], -1)
        self.assertEqual(result["missing"]["sequential_object_ratio"], "too_few_object_steps")
        self.assertEqual(result["support"]["sequential_object_ratio"], 1)  # denominator is always reported

    def test_denominator_is_reported_and_never_missing(self):
        """#191 review (h34hg0): how many flags the ratio used, 0 when there were none."""
        _, result = self.ratio([734101, 734102, 734103, 734104, 734105])
        self.assertEqual(result["support"]["sequential_object_ratio"], 4)
        _, uuid_only = self.ratio(["3f2a9c1e-5b7d-4c1a-9e2f-1a2b3c4d5e6f"])
        self.assertEqual(uuid_only["support"]["sequential_object_ratio"], 0)

    def test_numbers_older_than_the_lookback_are_forgotten(self):
        rows = collector_events(self.at([(0, 100), (400, 101)]), pseudonym_key=b"test-key-1234567890")
        self.assertEqual([row["record_sequential"] for row in rows], [-1, -1])  # 100 was 400 s ago

    def test_denominator_does_not_trip_the_numerical_guard(self):
        """A user who read one memo per window, then two unrelated memos, must not look anomalous.

        The denominator was first a feature; with 0 in every baseline window, Rules scored the
        later window at about 1e9. It is now window support, outside the scored feature vector.
        """
        base = datetime(2026, 11, 20, tzinfo=timezone.utc)
        def event(t, number):
            return to_event({"time": (base + timedelta(seconds=t)).isoformat(), "method": "GET",
                             "path": f"/api/memos/{number}", "status": 200, "duration_ms": 10,
                             "request": {"headers": {"authorization": "hmac:alice"}},
                             "response": {"headers": {"content-type": "application/json"},
                                          "body": {"bytes": 50, "logged": "full", "content": {"id": 1}}}})
        logs = [event(w * 600 + 10, w + 1) for w in range(12)] + [event(7210, 5), event(7220, 9)]
        rows = collector_events(logs, pseudonym_key=b"test-key-1234567890")
        cover = {"coverage_start": base.isoformat(), "coverage_end": (base + timedelta(seconds=7800)).isoformat()}
        windows = [window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"],
                          start=(base + timedelta(seconds=start)).isoformat(), seconds=300, **cover)
                   for start in [w * 600 for w in range(12)] + [7200]]
        reference = Reference(windows[:8], windows[8:12])
        frame = reference.frame(windows[12], case_id="two-memos")
        self.assertEqual(frame["support"]["sequential_object_ratio"], 1)
        self.assertEqual(Rules(reference).predict(frame)["decision"], "normal")

    def test_stride_chain_needs_twice_the_lookback_as_warm_up(self):
        """#191 review (h34hg0): B (window start) reuses A's stride, and A's step looked back to X.

        X is 350 s before the window, so a batch that starts only LOOKBACK_SECONDS before the window
        drops X and changes B. A batch that starts WARMUP_SECONDS (600 s) before gives the same flags.
        """
        log = self.at([(650, 2), (900, 4), (1000, 6)])  # X, A (warm-up), B (window starts at 1000 s)
        flags = lambda events: [row["record_sequential"] for row in collector_events(
            events, pseudonym_key=b"test-key-1234567890")]
        whole = flags(log)
        warmed = flags([event for event in self.at([(650, 2), (900, 4), (1000, 6)])
                        if stamp(event["time"]).timestamp() - stamp("2026-11-20T00:00:00Z").timestamp()
                        >= 1000 - WARMUP_SECONDS])
        self.assertEqual(whole, [-1, 0, 1])  # B repeats the stride 2 -> 4 -> 6
        self.assertEqual(warmed, whole)

    def test_same_flags_however_the_log_is_split_into_batches(self):
        """#191 review (J4EH00N): the value must not depend on where a batch was cut, given a warm-up."""
        log = self.at([(0, 10), (100, 11), (250, 30), (420, 12), (500, 13), (560, 31), (700, 14), (760, 15)])
        whole = collector_events(log, pseudonym_key=b"test-key-1234567890")
        # A second batch that starts 290 s before the window. This input has no stride chain, so even
        # less than WARMUP_SECONDS is enough here; the next test covers the case that needs all of it.
        later = collector_events(log[2:], pseudonym_key=b"test-key-1234567890")
        start, end = "2026-11-20T00:09:00+00:00", "2026-11-20T00:14:00+00:00"  # window [540 s, 840 s)
        values = [window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"], start=start, seconds=300,
                         coverage_start="2026-11-20T00:00:00+00:00", coverage_end=end)
                  for rows in (whole, later)]
        self.assertEqual(values[0]["values"]["sequential_object_ratio"], values[1]["values"]["sequential_object_ratio"])
        self.assertEqual(values[0]["support"], values[1]["support"])
        self.assertEqual((values[0]["values"]["sequential_object_ratio"], values[0]["support"]["sequential_object_ratio"]),
                         (2 / 3, 3))

    def test_enumeration_is_sequential(self):
        rows, result = self.ratio([734101, 734102, 734103, 734104, 734105])
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 1, 1, 1, 1])
        self.assertNotIn(None, [row["record_sequential"] for row in rows])
        self.assertNotIn("record_step", rows[0])  # steps are not kept
        self.assertEqual(result["values"]["sequential_object_ratio"], 1.0)
        self.assertNotIn("7341", json.dumps([{k: v for k, v in row.items() if k != "record_id"} for row in rows]))

    def test_descending_enumeration_counts(self):
        _, result = self.ratio([50, 49, 48, 47])
        self.assertEqual(result["values"]["sequential_object_ratio"], 1.0)

    def test_scattered_reads_are_not_sequential(self):
        rows, result = self.ratio([2, 40, 7, 7, 300])
        # steps to the nearest seen number: 38, 5, 0 (revisit), 260
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 0, 0, 0, 0])
        self.assertEqual(result["values"]["sequential_object_ratio"], 0)

    def test_back_and_forth_between_own_adjacent_objects_is_not_enumeration(self):
        rows, result = self.ratio([105, 106, 105, 106, 105])
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 1, 0, 0, 0])  # revisits never count
        self.assertEqual(result["values"]["sequential_object_ratio"], 1 / 4)  # only 105 -> 106 is new

    def test_enumeration_with_normal_reads_in_between(self):
        rows, result = self.ratio([101, 5, 102, 7, 103])
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 0, 1, 0, 1])
        self.assertEqual(result["values"]["sequential_object_ratio"], 2 / 4)

    def test_constant_stride_enumeration(self):
        rows, result = self.ratio([2, 4, 6, 8, 10])
        self.assertEqual([row["record_sequential"] for row in rows], [-1, 0, 1, 1, 1])
        self.assertEqual(result["values"]["sequential_object_ratio"], 3 / 4)

    def test_gaps_filled_in_random_order(self):
        _, result = self.ratio([10, 14, 12, 11, 13])  # 11 and 13 sit next to seen numbers
        self.assertEqual(result["values"]["sequential_object_ratio"], 2 / 4)

    def test_limit_opening_own_consecutive_objects_looks_like_enumeration(self):
        """Known limit (docs section 9): the feature cannot tell own objects from others' objects."""
        _, result = self.ratio([201, 202, 203, 204, 205])  # e.g. five memos this user created in a row
        self.assertEqual(result["values"]["sequential_object_ratio"], 1.0)

    def test_non_numeric_or_single_ids_have_no_steps(self):
        uuids = ["3f2a9c1e-5b7d-4c1a-9e2f-1a2b3c4d5e6f", "3f2a9c1e-5b7d-4c1a-9e2f-1a2b3c4d5e70"]
        for ids in (uuids, [7]):
            rows, result = self.ratio(ids)
            self.assertTrue(all(row["record_id"] for row in rows))  # recognised as object IDs
            self.assertEqual(result["values"]["sequential_object_ratio"], -1)
            self.assertEqual(result["missing"]["sequential_object_ratio"], "no_numeric_object_steps")

    def test_steps_follow_time_per_actor_and_api(self):
        """Input order, other users and other APIs do not form a chain; anonymous requests have no step."""
        mine = self.events([10, 11], start=0) + self.events([12], start=5)
        other_user = self.events([13], actor="hmac:bob", start=6)
        other_api = self.events([14], path="/api/notes/{}", start=7)
        anonymous = self.events([15], actor=None, start=8)
        rows = collector_events(list(reversed(mine)) + other_user + other_api + anonymous,
                                pseudonym_key=b"test-key-1234567890")
        self.assertEqual([row["record_sequential"] for row in rows], [1, 1, -1, -1, -1, -1])

    def test_repository_gateway_sample(self):
        """#174 sample log: one actor read objects 2, 3, 4, 9 (docs section 5)."""
        lines = (Path(__file__).parent / "data" / "gateway_access.jsonl").read_text(encoding="utf-8").splitlines()
        events = collector_events([to_event(json.loads(line)) for line in lines], pseudonym_key=b"test-key-1234567890")
        target = next(e for e in events if e["api_id"] == "GET /api/records/{id}" and e["status"] == 403)
        result = window(events, api_id=target["api_id"], actor=target["actor"], start="2026-10-30T06:00:00+00:00",
                        seconds=300, coverage_start="2026-10-30T06:00:00+00:00",
                        coverage_end="2026-10-30T06:05:00+00:00")
        flags = [e["record_sequential"] for e in events if e["actor"] == target["actor"] and e["api_id"] == target["api_id"]]
        self.assertEqual(flags, [-1, 1, 1, 0])  # 2 -> 3 -> 4 -> 9
        self.assertEqual(result["values"]["sequential_object_ratio"], 2 / 3)


if __name__ == "__main__":
    unittest.main()
