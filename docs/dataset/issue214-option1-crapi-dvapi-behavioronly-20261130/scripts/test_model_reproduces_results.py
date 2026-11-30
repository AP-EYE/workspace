"""Load each persisted joblib model, re-score the committed windows, and require the saved results.json / bola_detail.json numbers.

    C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py

Per app: bundle contract; sha256 == models/SHA256SUMS; thresholds == results.json tracks.A (1e-12); eval FP, attack detected
and per-basis detected counts for fp5/fp10/max_cal == results.json (from the LOADED joblib model); cal FPR matches; a fresh refit
on the train split gives bit-identical scores (determinism); the two baseline variants (A_no_ua, A_request_count_only) refit on
the train split reproduce results.json tracks; the real-BOLA request rows (bola_detail.json) are re-scored from the loaded model
and match score (4 dp), per-threshold detection and the aggregate 0/1, 0/8-2/8 counts; the owner features are absent in every
window; train/cal/eval windows are all label=normal.
"""
from __future__ import annotations

import hashlib
import pathlib
import sys
import unittest

import joblib
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pilot_model as P  # noqa: E402

EXPECTED_SPLITS = {"train": 211, "calibration": 44, "evaluation": 40}
# headline numbers frozen from the pilot's results (also asserted against results.json, so drift in either is caught)
EXPECTED_BOLA = {"crapi": {"scored": 1, "detected": {"fp5": 0, "fp10": 0, "max_cal": 0}},
                 "dvapi": {"scored": 8, "detected": {"fp5": 0, "fp10": 2, "max_cal": 0}}}


class Reproduce(unittest.TestCase):
    def test_sha256_manifest(self):
        text = (P.ROOT / "models" / "SHA256SUMS").read_text()
        sums = {line.split("  ")[1]: line.split("  ")[0] for line in text.splitlines() if line}
        self.assertEqual(set(sums), set(P.APPS.values()))
        for name, digest in sums.items():
            self.assertEqual(hashlib.sha256((P.ROOT / "models" / name).read_bytes()).hexdigest(), digest, name)

    def check_app(self, app):
        bundle = joblib.load(P.ROOT / "models" / P.APPS[app])
        full, sp = P.load_results(app), P.split(P.load_windows(app))
        res = full["tracks"]["A"]
        self.assertEqual(bundle["columns"], P.TRACK_A)
        self.assertEqual(bundle["columns"], res["columns"])
        self.assertFalse(bundle["threshold_validated"])
        self.assertEqual(bundle["feature_version"], "screening-features/6")
        for owner_col in ("owner_other_ratio", "sequential_owner_count"):
            self.assertNotIn(owner_col, bundle["columns"])
            self.assertTrue(all(w["values"][owner_col] == -1 for s in sp.values() for w in s), f"{app} {owner_col} must be absent everywhere")
        self.assertEqual({k: len(v) for k, v in sp.items()}, {**EXPECTED_SPLITS, "attack": res["n_attack"]})
        self.assertEqual((bundle["n_train_windows"], bundle["n_cal_windows"]), (res["n_train"], res["n_cal"]))
        for s in ("train", "calibration", "evaluation"):
            self.assertTrue(all(w["label"] == "normal" and not w["bases"] for w in sp[s]))
        self.assertTrue(all(w["label"] == "attack" for w in sp["attack"]))
        m = bundle["model"]
        params = m.get_params()
        self.assertEqual((params["n_estimators"], params["random_state"], params["contamination"], params["n_jobs"]), (100, 172, "auto", 1))
        Xcal, Xev, Xat = (P.matrix(sp[s], bundle["columns"]) for s in ("calibration", "evaluation", "attack"))
        thr = P.thresholds(m, Xcal)
        for label in ("fp5", "fp10", "max_cal"):
            r = res[label]
            self.assertAlmostEqual(thr[label], r["threshold"], delta=1e-12, msg=f"{app} {label} threshold")
            self.assertAlmostEqual(bundle["thresholds"][label], r["threshold"], delta=1e-12)
            self.assertEqual(int((P.score(m, Xev) > thr[label]).sum()), r["eval_fp"], f"{app} {label} eval_fp")
            self.assertEqual(int((P.score(m, Xat) > thr[label]).sum()), r["attack_detected"], f"{app} {label} attack_detected")
            self.assertAlmostEqual(float((P.score(m, Xcal) > thr[label]).mean()), r["cal_fpr"], places=4)
            for basis, b in r["by_basis"].items():
                idx = [i for i, w in enumerate(sp["attack"]) if basis in w["bases"]]
                self.assertEqual((len(idx), int((P.score(m, Xat[idx]) > thr[label]).sum())), (b["windows"], b["detected"]), f"{app} {label} {basis}")
        fresh = P.fit(P.matrix(sp["train"], P.TRACK_A))     # determinism: refit == persisted
        np.testing.assert_array_equal(P.score(fresh, Xat), P.score(m, Xat))

        # baselines (refit on the same train split; not persisted) must reproduce results.json too
        for variant, cols in P.VARIANTS.items():
            mv = P.fit(P.matrix(sp["train"], cols))
            tv = P.thresholds(mv, P.matrix(sp["calibration"], cols))
            Xe, Xa = P.matrix(sp["evaluation"], cols), P.matrix(sp["attack"], cols)
            self.assertEqual(cols, full["tracks"][variant]["columns"])
            for label in ("fp5", "fp10", "max_cal"):
                rv = full["tracks"][variant][label]
                self.assertAlmostEqual(tv[label], rv["threshold"], delta=1e-12, msg=f"{app} {variant} {label}")
                self.assertEqual((int((P.score(mv, Xe) > tv[label]).sum()), int((P.score(mv, Xa) > tv[label]).sum())),
                                 (rv["eval_fp"], rv["attack_detected"]), f"{app} {variant} {label}")

        # real BOLA request rows: inherit the score of their window; re-score from the LOADED model
        bola = P.load_bola(app)
        self.assertEqual(bola, full["bola"])
        self.assertEqual(bola["scored_requests"], EXPECTED_BOLA[app]["scored"])
        scores = P.score(m, Xat)
        det = {k: 0 for k in ("fp5", "fp10", "max_cal")}
        for row in bola["rows"]:
            if not row["scored_window"]:
                continue
            i = row["window_index"]
            self.assertIn("fixture_cross_account_probe", sp["attack"][i]["bases"])
            self.assertEqual(sp["attack"][i]["requests"], row["window_requests"])
            self.assertAlmostEqual(float(scores[i]), row["score"], places=4)
            for label in det:
                hit = bool(scores[i] > thr[label])
                self.assertEqual(hit, row["detected"][label], f"{app} bola row {i} {label}")
                det[label] += hit
        self.assertEqual(det, bola["detected_requests"])
        self.assertEqual(det, EXPECTED_BOLA[app]["detected"])
        summary = {k: (res[k]["eval_fp"], res[k]["attack_detected"], res[k]["attack_n"]) for k in ("fp5", "fp10", "max_cal")}
        print(f"\n{app}: thresholds={thr}\n{app}: (eval_fp, attack_detected, attack_n)={summary}\n{app}: real-BOLA requests detected {det} of {bola['scored_requests']} -> reproduced from joblib")

    def test_crapi(self):
        self.check_app("crapi")

    def test_dvapi(self):
        self.check_app("dvapi")


if __name__ == "__main__":
    unittest.main(verbosity=2)
