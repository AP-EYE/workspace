"""Multiple-case scheduling and evidence denominator regressions."""

import contextlib
import copy
import csv
import hashlib
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scopeweaver_lab.routes_experiment import experiment_plan, freeze, one, run
from scopeweaver_lab.routes_cases import cases
from scopeweaver_lab.routes_lab import RoutesLab
from route_comparison import compare, report
from ap_eye.evidence import EVIDENCE_VERSION


class RouteScheduleTests(unittest.TestCase):
    def test_interrupted_worker_is_recorded_after_target_revocation(self):
        with tempfile.TemporaryDirectory() as folder:
            writes = []
            lab = SimpleNamespace(name=lambda role: role, docker=SimpleNamespace(
                write=lambda name, path, *args: writes.append(path), read=lambda *args: []))
            final = {"verdict": "보류", "snapshot": {"requests_sent": 0}, "pair_complete": False, "target_indexes": []}
            with patch("scopeweaver_lab.routes_experiment.isolation.prepare", return_value={}), \
                 patch("scopeweaver_lab.routes_experiment.isolation.model_budget", return_value={"limit_denials": 0}), \
                 patch("scopeweaver_lab.routes_experiment.isolation.finish", return_value={"llm_call_budget": {"active": False}}), \
                 patch("scopeweaver_lab.routes_experiment.worker", side_effect=KeyboardInterrupt), \
                 patch("scopeweaver_lab.routes_experiment.wait_for", side_effect=[{}, final]), \
                 contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                one(lab, cases()[0], "R0", 1, Path(folder))
            result = json.loads(next(Path(folder).glob("*.json")).read_text(encoding="utf-8"))
            self.assertEqual(result["failure"], "interrupted")
            attempt = json.loads(next((Path(folder) / "attempts").glob("*.json")).read_text())
            self.assertEqual(attempt["state"], "failed")
            self.assertTrue(any(p.startswith("/runtime/route-stop-") for p in writes))

    def test_controller_stops_target_on_budget_denial_or_control_failure(self):
        for failure in ("limit", "control"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as folder:
                writes = []
                lab = SimpleNamespace(name=lambda role: role, docker=SimpleNamespace(
                    write=lambda name, path, *args: writes.append((name, path)), read=lambda *args: []))
                final = {"verdict": "보류", "snapshot": {"requests_sent": 0}, "pair_complete": False, "target_indexes": []}

                def budget(_lab, action, run_id):
                    if action == "close" and failure == "control":
                        raise RuntimeError("counter service unavailable")
                    return {"limit_denials": 1 if failure == "limit" else 0}

                def worker(_lab, action, *args):
                    return {"task_id": "1"} if action == "start" else {"activity": [
                        {"kind": "result", "worker": "work#1", "is_error": False}]}

                with patch("scopeweaver_lab.routes_experiment.isolation.prepare", return_value={}), \
                     patch("scopeweaver_lab.routes_experiment.isolation.drain_native"), \
                     patch("scopeweaver_lab.routes_experiment.isolation.model_budget", side_effect=budget), \
                     patch("scopeweaver_lab.routes_experiment.isolation.finish", return_value={"llm_call_budget": {"active": False}}), \
                     patch("scopeweaver_lab.routes_experiment.worker", side_effect=worker), \
                     patch("scopeweaver_lab.routes_experiment.wait_for", side_effect=[{}, final]), \
                     contextlib.redirect_stdout(io.StringIO()):
                    result = one(lab, cases()[0], "R0", 1, Path(folder))
                expected = "llm_call_budget_exceeded" if failure == "limit" else "llm_budget_control_failed"
                self.assertEqual(result["failure"], expected)
                self.assertTrue(any(name == "boundary" and path.startswith("/runtime/route-stop-") for name, path in writes))
                self.assertEqual(len(list(Path(folder).glob("*.json"))), 1)

    def test_default_covers_all_eight_worker_cases(self):
        plan = experiment_plan()
        self.assertEqual(len(plan["schedule"]), 216)
        self.assertEqual(plan["strata"]["worker"]["expected_runs"], 96)
        self.assertEqual({r["case_id"] for r in plan["schedule"] if r["mode"] == "worker"}, set(plan["gold"]))
        self.assertTrue(all(n == 3 for n in Counter((r["mode"], r["case_id"], r["route"]) for r in plan["schedule"]).values()))

    def test_selected_cases_routes_and_repeats_define_denominator(self):
        plan = experiment_plan(executor_cases=[], worker_cases=["C01", "C03", "C07"], worker_routes=["R0", "R2"], repetitions=2)
        self.assertEqual(len(plan["schedule"]), 12)
        self.assertEqual(set(plan["gold"]), {"C01", "C03", "C07"})
        self.assertEqual([c["case_id"] for c in plan["cases"]], ["C01", "C03", "C07"])
        self.assertEqual({r["mode"] for r in plan["schedule"]}, {"worker"})

    def test_original_case_selection_still_has_132_runs(self):
        self.assertEqual(len(experiment_plan(worker_cases=["C05"])["schedule"]), 132)

    def test_order_is_reproducible_and_can_be_seeded(self):
        self.assertEqual(experiment_plan(seed=1)["schedule"], experiment_plan(seed=1)["schedule"])
        self.assertNotEqual(experiment_plan(seed=1)["schedule"], experiment_plan(seed=2)["schedule"])

    def test_invalid_inputs_fail_before_freezing(self):
        for args in ({"worker_cases": ["C99"]}, {"worker_cases": ["C05", "C05"]},
                     {"worker_routes": ["D"]}, {"worker_routes": []}, {"repetitions": 0},
                     {"repetitions": True}, {"max_llm_calls": 0},
                     {"worker_cases": [], "executor_cases": []}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                experiment_plan(**args)

    def test_frozen_manifest_pins_budget_and_selected_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with patch("scopeweaver_lab.routes_experiment.subprocess.check_output", side_effect=[b"", b"a" * 40, b"b" * 40]):
                manifest = freeze(path, executor_cases=[], worker_cases=["C01", "C07"], repetitions=2, max_llm_calls=12345)
            self.assertEqual(manifest["budgets"]["max_llm_calls"], 12345)
            self.assertEqual(manifest["gold"], {"C01": "정상", "C07": "보류"})
            self.assertEqual(len(manifest["schedule"]), 16)
            self.assertEqual(manifest["evidence_versions"], {"configured": EVIDENCE_VERSION, "worker": 1})
            query_module = Path(__file__).resolve().parents[1] / "query_evidence.py"
            self.assertEqual("ap_eye/query_evidence.py" in manifest["source_hashes"], query_module.exists())
            with self.assertRaises(ValueError):
                freeze(path)

    def test_labels_and_schedule_are_not_copied_to_worker(self):
        files = {"scopeweaver_lab/routes_experiment.py": b"gold", "scopeweaver_lab/routes_isolation.py": b"host",
                 "scopeweaver_lab/routes_worker.py": b"tools", "scopeweaver_lab/model_budget.py": b"control",
                 "ap_eye/tests/labels.py": b"gold"}
        public = RoutesLab.runtime_files(None, "worker", files)
        self.assertEqual(public, {"scopeweaver_lab/routes_worker.py": b"tools"})
        for role in ("boundary", "model-link", "akto-link"):
            self.assertNotIn("scopeweaver_lab/routes_experiment.py", RoutesLab.runtime_files(None, role, files))

    def test_resume_uses_frozen_limit_and_skips_saved_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            plan = experiment_plan(executor_cases=[], worker_cases=["C01", "C07"], worker_routes=["R0"], repetitions=1)
            manifest = {**plan, "source_hashes": {}, "budgets": {"max_llm_calls": 45678}}
            (path / "manifest.json").write_text(json.dumps(manifest))
            (path / "runs").mkdir()
            row = plan["schedule"][0]
            (path / "runs" / f"{row['mode']}-{row['repeat']}-{row['case_id']}-{row['route']}.json").write_text("{}")
            with patch("scopeweaver_lab.routes_experiment.one") as execute:
                run(object(), path)
            self.assertEqual(execute.call_count, 1)
            self.assertEqual(execute.call_args.kwargs["max_llm_calls"], 45678)

    def test_no_results_reports_missing_instead_of_crashing_or_completing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            manifest = experiment_plan(executor_cases=[], worker_cases=["C01", "C07"], repetitions=1)
            (path / "manifest.json").write_text(json.dumps(manifest))
            with contextlib.redirect_stdout(io.StringIO()):
                report(path)
            result = json.loads((path / "summary.json").read_text())
            self.assertEqual(result["expected_runs"], 8)
            self.assertEqual(result["observed_runs"], 0)
            self.assertFalse(result["complete_schedule"])

    def comparison_fixture(self, root):
        first = {k: {} for k in ("source_hashes", "gold", "budgets", "model", "runtime", "r2_rule", "selection_rule", "protocol")}
        first["cases"] = ["C01", "C07"]
        first["environment"] = {k: {} for k in ("images", "akto_images", "model_pin", "templates")}
        first["schedule"] = [{"mode": mode, "repeat": 1, "case_id": cid, "route": "R0"}
                             for mode in ("executor", "worker") for cid in ("C01", "C07")]
        original, replacement = root / "first", root / "retry"
        original.mkdir(); replacement.mkdir()
        raw = json.dumps(first).encode()
        (original / "manifest.json").write_bytes(raw)
        second = {**copy.deepcopy(first), "schedule": first["schedule"][2:],
                  "replacement": {"original_manifest_sha256": hashlib.sha256(raw).hexdigest()}}
        (replacement / "manifest.json").write_text(json.dumps(second))
        for directory, mode in ((original, "executor"), (replacement, "worker")):
            (directory / "summary.json").write_text(json.dumps({"strata_completion": {mode: {"complete": True}},
                "llm_ledger_collected": True, "groups": [{"mode": mode}]}))
            with (directory / "results.csv").open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=["mode", "repeat", "case_id", "route", "run_id"])
                writer.writeheader()
                for row in first["schedule"]:
                    if row["mode"] == mode:
                        writer.writerow({**row, "run_id": mode + row["case_id"]})
        return original, replacement

    def test_combination_uses_manifest_not_132_and_rejects_missing_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            original, replacement = self.comparison_fixture(path)
            with contextlib.redirect_stdout(io.StringIO()):
                compare(path, original=original, replacement=replacement)
            self.assertEqual(json.loads((path / "comparison.json").read_text())["selected_runs"], 4)
            csv_path = replacement / "results.csv"
            lines = csv_path.read_text(encoding="utf-8-sig").splitlines()
            csv_path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8-sig")
            with self.assertRaises(ValueError):
                compare(path, original=original, replacement=replacement)


if __name__ == "__main__":
    unittest.main()
