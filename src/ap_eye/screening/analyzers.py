"""Interchangeable provisional window rules, fitted IsolationForest and SemIf."""
from __future__ import annotations

import math
from time import perf_counter

from ap_eye.analyzers.contract import AnalyzerUnavailable, make_result
from ap_eye.analyzers import semif
from .features import MISSING, Reference, finite, present

VERSION = "0.1.0"
SCREENING_QUESTION = "Does this API traffic need deeper review for unusual activity or missing essential evidence?"
SCREENING_OPTIONS = (
    "The traffic matches usual behavior; there is no review signal in the supplied observations.",
    "The traffic deviates from usual behavior and needs deeper review; this is not a BOLA verdict.",
    "Essential observations are missing; do not treat the traffic as confirmed normal.",
)


def usable(reference: Reference, frame: dict) -> None:
    reference.check_frame(frame)
    if any(value == MISSING for value in frame["observed_window"]):
        raise AnalyzerUnavailable("required observation features are missing")
    if not all(finite(value) and value >= 0 for value in frame["observed_window"]):
        raise ValueError("observation must contain finite nonnegative numbers")


def signals(frame: dict, raw: dict) -> dict:
    observed = {"anomaly_score": raw["score"]}
    deviations = {}
    for index, name in enumerate(frame["features"]):
        value = frame["observed_window"][index]
        if present(value):
            observed[name] = value
            historical = [row[index] for row in frame["baseline_windows"]]
            low, high = min(historical), max(historical)
            if value < low or value > high:
                # This is a factual range comparison, not an invented feature
                # contribution or an independently calibrated attack detector.
                deviations["reference_deviation_" + name] = {
                    "matched": True, "observed": {name: value},
                    "limits": {name: low if value < low else high}}
    # No feature attribution is invented for ML/LLM. Only the actual score gate
    # has a limit; raw feature values are context, not independently matched rules.
    return {"first_stage_selection": {"matched": True, "observed": observed,
                                       "limits": {"anomaly_score": raw["threshold"]}}, **deviations}


class Stage:
    name = "abstract"

    def __init__(self, reference: Reference):
        self.reference = reference

    def predict(self, frame: dict) -> dict:
        started = perf_counter()
        try:
            usable(self.reference, frame)
            raw = self.evaluate(frame)
        except AnalyzerUnavailable as error:
            raw = make_result(self.name, VERSION, frame.get("api_id", ""), "unavailable", error=str(error))
        except Exception as error:
            # Fixed message: arbitrary upstream text may contain prompt or model paths.
            raw = make_result(self.name, VERSION, frame.get("api_id", ""), "error",
                              error=type(error).__name__ + ": screening analysis failed")
        return self._finish(frame, raw, started)

    def _finish(self, frame: dict, raw: dict, started: float) -> dict:
        decision = "insufficient" if raw["status"] != "ok" else (
            "insufficient" if raw["detail"].get("decision") == "insufficient" else
            "suspect" if raw["anomalous"] else "normal")
        return {**raw, "schema_version": "screening-result-v0", "case_id": frame.get("case_id"),
                "reference_id": frame.get("reference_id"), "feature_version": frame.get("feature_version"),
                "decision": decision, "elapsed_seconds": perf_counter() - started,
                "signals": signals(frame, raw) if raw["status"] == "ok" and decision != "normal" else {},
                "meaning": "first-stage review candidate, never an authorization verdict"}


class Rules(Stage):
    """A new explicit baseline on common features; not the existing baseline-rules pack."""
    name = "window-rules-provisional"

    def evaluate(self, frame: dict) -> dict:
        ratios = {}
        for index, name in enumerate(frame["features"]):
            baseline = [row[index] for row in frame["baseline_windows"]]
            value = frame["observed_window"][index]
            if name in ("median_gap_seconds", "min_gap_seconds"):
                limit = min(baseline) / 3
                ratios[name] = limit / max(value, 1e-9)
            else:
                floor = .2 if name.endswith("_ratio") else 1e-9
                limit = max(max(baseline) * 3, floor)
                ratios[name] = value / limit
        score = max(ratios.values())
        return make_result(self.name, VERSION, frame["api_id"], "ok", score=score, threshold=1.0,
                           anomalous=score > 1.0,
                           detail={"method": "fixed 3x historical bound, ratio floor 0.2; unvalidated",
                                   "normalized_rule_scores": ratios})


class IsolationForest(Stage):
    """Fit on training only; choose the maximum held-out calibration score as threshold."""
    name = "window-isolation-forest"

    def __init__(self, reference: Reference):
        super().__init__(reference)
        self.model = None
        try:
            import sklearn
            from sklearn.ensemble import IsolationForest as Estimator
        except ImportError:
            return
        self.library_version = sklearn.__version__
        rows = [[w["values"][name] for name in reference.features] for w in reference.training]
        calibration = [[w["values"][name] for name in reference.features] for w in reference.calibration]
        self.model = Estimator(n_estimators=100, random_state=172, contamination="auto", n_jobs=1).fit(rows)
        self.threshold = max(-float(value) for value in self.model.score_samples(calibration))

    def evaluate(self, frame: dict) -> dict:
        if self.model is None:
            raise AnalyzerUnavailable("scikit-learn is not installed")
        score = -float(self.model.score_samples([frame["observed_window"]])[0])
        return make_result(self.name, VERSION, frame["api_id"], "ok", score=score, threshold=self.threshold,
                           anomalous=score > self.threshold,
                           detail={"method": "IsolationForest", "library": self.library_version,
                                   "random_state": 172, "training_windows": len(self.reference.training),
                                   "calibration_windows": len(self.reference.calibration),
                                   "threshold_method": "max held-out normal calibration score; provisional"})


class StandardizedDistance(Stage):
    """Minimal learned statistical baseline: fit means/scales, hold out threshold data."""
    name = "window-standardized-distance"

    def __init__(self, reference: Reference):
        super().__init__(reference)
        self.scaler = None
        try:
            import sklearn
            from sklearn.preprocessing import StandardScaler
        except ImportError:
            return
        self.library_version = sklearn.__version__
        training = [[w["values"][name] for name in reference.features] for w in reference.training]
        calibration = [[w["values"][name] for name in reference.features] for w in reference.calibration]
        self.scaler = StandardScaler().fit(training)
        self.threshold = max(max(abs(float(value)) for value in row) for row in self.scaler.transform(calibration))

    def evaluate(self, frame: dict) -> dict:
        if self.scaler is None:
            raise AnalyzerUnavailable("scikit-learn is not installed")
        transformed = self.scaler.transform([frame["observed_window"]])[0]
        score = max(abs(float(value)) for value in transformed)
        return make_result(self.name, VERSION, frame["api_id"], "ok", score=score, threshold=self.threshold,
                           anomalous=score > self.threshold,
                           detail={"method": "maximum absolute learned standardized distance", "library": self.library_version,
                                   "mean": self.scaler.mean_.tolist(), "scale": self.scaler.scale_.tolist(),
                                   "training_windows": len(self.reference.training),
                                   "calibration_windows": len(self.reference.calibration),
                                   "threshold_method": "max held-out normal calibration distance; provisional"})


class SemIf(Stage):
    name = "window-semif-provisional"

    def __init__(self, reference: Reference, *, scorer=None):
        super().__init__(reference)
        self.scorer = scorer

    def evaluate(self, frame: dict) -> dict:
        row = semif.build_row(frame, row_id=frame["case_id"])
        lines = ["Observed API traffic window. No authorization policy is required for anomaly screening."]
        for name, value in row["state"]["observed"].items():
            usual = row["state"]["usual"][name]
            ratio = value / usual["max"] if usual["max"] else None
            lines.append(f"{name}: observed={value}; historical median={usual['median']}; "
                         f"historical max={usual['max']}; observed/max={ratio}.")
        row.update(state="\n".join(lines), question=SCREENING_QUESTION,
                   options=[{"id": key, "description": text} for key, text in zip(semif.OPTIONS, SCREENING_OPTIONS)])
        result = (self.scorer or semif._load_scorer())(row)
        ids = result.get("option_ids", list(semif.OPTIONS))
        values = result["probabilities"]
        if len(ids) != 3 or set(ids) != set(semif.OPTIONS) or len(values) != 3:
            raise ValueError("invalid option score shape")
        if not all(finite(v) and 0 <= v <= 1 for v in values) or not math.isclose(sum(values), 1, abs_tol=1e-6):
            raise ValueError("invalid option score values")
        probabilities = dict(zip(ids, values))
        score = 1 - probabilities["normal"]
        return make_result(self.name, VERSION, frame["api_id"], "ok", score=score, threshold=.05,
                           anomalous=score > .05,
                           detail={"method": "SemIf local conditional option scores, not official Jev",
                                   "decision": max(probabilities, key=probabilities.get),
                                   "probabilities": probabilities, "prompt_sha256": result.get("prompt_sha256"),
                                   "input_tokens": result.get("input_tokens"), "model": result.get("model"),
                                   "threshold_status": "unvalidated 0.05 placeholder"})


class GuardedSemIf(Stage):
    """SemIf plus explicit numerical bounds; raw model output remains visible.

    The final score is a maximum of normalized threshold margins, not a model
    probability. A high-confidence normal option cannot suppress a numerical alert.
    """
    name = "window-semif-with-numeric-guard"

    def __init__(self, reference: Reference, *, scorer=None):
        super().__init__(reference)
        self.model_stage = SemIf(reference, scorer=scorer)
        self.guard_stage = Rules(reference)

    def predict(self, frame: dict) -> dict:
        result = super().predict(frame)
        if result["status"] != "unavailable":
            return result
        # Some observation features cannot be computed (e.g. one request with an unknown UA kind makes
        # ua_automation_ratio -1). SemIf needs them all, but the numerical guard still checks the ones
        # that are computable, so a burst is not hidden behind one missing value (PR #236 review).
        # Without a numerical alert the result stays "unavailable": missing evidence is not "normal".
        started = perf_counter()
        try:
            self.reference.check_frame(frame)
            keep = [i for i, value in enumerate(frame["observed_window"]) if value != MISSING]
            if not keep or len(keep) == len(frame["observed_window"]):
                return result
            partial = {**frame, "features": [frame["features"][i] for i in keep],
                       "observed_window": [frame["observed_window"][i] for i in keep],
                       "baseline_windows": [[row[i] for i in keep] for row in frame["baseline_windows"]]}
            if not all(finite(value) and value >= 0 for value in partial["observed_window"]):
                return result
            numerical = self.guard_stage.evaluate(partial)
        except Exception:  # the full check above already reported why; keep that result
            return result
        if not numerical["anomalous"]:
            return result
        missing = [name for name, value in zip(frame["features"], frame["observed_window"]) if value == MISSING]
        raw = make_result(self.name, VERSION, frame["api_id"], "ok", score=numerical["score"] / numerical["threshold"],
                          threshold=1.0, anomalous=True,
                          detail={"method": "explicit numerical guard on the computable features; SemIf not run",
                                  "score_meaning": "numerical score/1; not probability",
                                  "model_result": {"status": result["status"], "error": result.get("error")},
                                  "numeric_guard_result": numerical, "numeric_guard_triggered": True,
                                  "model_failed": True, "missing_features": missing, "decision": "suspect"})
        return self._finish(partial, raw, started)

    def evaluate(self, frame: dict) -> dict:
        numerical = self.guard_stage.predict(frame)
        model = self.model_stage.predict(frame)
        guard_alert = numerical["status"] == "ok" and numerical["anomalous"]
        if model["status"] != "ok" and not guard_alert:
            if model["status"] == "unavailable":
                raise AnalyzerUnavailable("SemIf unavailable and no numerical alert")
            raise ValueError("SemIf failed and no numerical alert")
        model_margin = model["score"] / model["threshold"] if model["status"] == "ok" else 0.0
        guard_margin = numerical["score"] / numerical["threshold"] if numerical["status"] == "ok" else 0.0
        score = max(model_margin, guard_margin)
        return make_result(self.name, VERSION, frame["api_id"], "ok", score=score, threshold=1.0,
                           anomalous=score > 1.0,
                           detail={"method": "SemIf conditional scores plus explicit numerical guard",
                                   "score_meaning": "max(model score/0.05, numerical score/1); not probability",
                                   "model_result": model, "numeric_guard_result": numerical,
                                   "numeric_guard_triggered": bool(guard_alert),
                                   "model_failed": model["status"] != "ok",
                                   "decision": model.get("detail", {}).get("decision")})


def run(frame: dict, stages: dict[str, Stage], *, selected: str) -> dict:
    if selected not in stages:
        raise ValueError("unknown first-stage selector")
    results = {name: stage.predict(frame) for name, stage in stages.items()}
    return {"case_id": frame["case_id"], "selected": selected,
            "first_stage": results[selected], "comparison": results,
            "scope": "provisional same-input comparison; no final BOLA verdict"}
