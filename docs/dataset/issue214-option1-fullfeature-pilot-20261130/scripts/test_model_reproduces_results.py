"""Load each persisted joblib model, re-score the committed windows, and require the saved results.json numbers.

    C:/Python314/python.exe -W ignore scripts/test_model_reproduces_results.py

Per app: bundle contract; sha256 == models/SHA256SUMS; thresholds == results.json tracks.A (1e-12); eval FP, attack detected
and per-basis detected counts for fp5/fp10/max_cal == results.json; cal FPR matches; a fresh refit on the train split gives
bit-identical scores (determinism); train/cal/eval windows are all label=normal.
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


class Reproduce(unittest.TestCase):
    def test_sha256_manifest(self):
        text = (P.ROOT / "models" / "SHA256SUMS").read_text()
        sums = {line.split("  ")[1]: line.split("  ")[0] for line in text.splitlines() if line}
        self.assertEqual(set(sums), set(P.APPS.values()))
        for name, digest in sums.items():
            self.assertEqual(hashlib.sha256((P.ROOT / "models" / name).read_bytes()).hexdigest(), digest, name)

    def check_app(self, app):
        bundle = joblib.load(P.ROOT / "models" / P.APPS[app])
        res, sp = P.load_results(app)["tracks"]["A"], P.split(P.load_windows(app))
        self.assertEqual(bundle["columns"], P.TRACK_A)
        self.assertEqual(bundle["columns"], res["columns"])
        self.assertFalse(bundle["threshold_validated"])
        self.assertEqual(bundle["feature_version"], "screening-features/6")
        self.assertEqual({k: len(v) for k, v in sp.items()},
                         {"train": 211, "calibration": 40, "evaluation": 38, "attack": res["n_attack"]})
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
                self.assertEqual((len(idx), int((P.score(m, Xat[idx]) > thr[label]).sum())), (b["windows"], b["detected"]),
                                 f"{app} {label} {basis}")
        fresh = P.fit(P.matrix(sp["train"], P.TRACK_A))     # determinism: refit == persisted
        np.testing.assert_array_equal(P.score(fresh, Xat), P.score(m, Xat))
        summary = {k: (res[k]["eval_fp"], res[k]["attack_detected"], res[k]["attack_n"]) for k in ("fp5", "fp10", "max_cal")}
        print(f"\n{app}: thresholds={thr}\n{app}: (eval_fp, attack_detected, attack_n)={summary} -> reproduced from joblib")

    def test_vulnbank(self):
        self.check_app("vulnbank")

    def test_vulnshop(self):
        self.check_app("vulnshop")


if __name__ == "__main__":
    unittest.main(verbosity=2)
