"""Render the result tables of README.md from data/<app>/results.json, and cross-check them against data/<app>/windows.json.

    C:/Python314/python.exe scripts/make_tables.py            # prints the markdown tables used in README.md
Cross-checks (assert): feature presence counts recomputed from windows.json (-1 == missing) equal results.json; split sizes equal
window_counts; every normal split window is label=normal.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pilot_model as P  # noqa: E402

FEATURES = ["request_count", "requests_per_second", "distinct_object_count", "sequential_object_ratio", "sequential_owner_count",
            "owner_other_ratio", "median_gap_seconds", "min_gap_seconds", "auth_failure_ratio", "not_found_ratio", "other_error_ratio",
            "response_bytes_mean", "response_bytes_max", "response_bytes_sum", "request_bytes_mean", "duration_ms_mean",
            "response_object_sum", "ip_distinct_count", "ua_distinct_count", "ua_automation_ratio", "ip_reputation"]


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def crosscheck(app, r):
    sp = P.split(P.load_windows(app))
    wc = r["window_counts"]
    assert {k: len(v) for k, v in sp.items()} == {"train": wc["train"], "calibration": wc["calibration"], "evaluation": wc["evaluation"], "attack": wc["attack_labelled"]}
    normal = sp["train"] + sp["calibration"] + sp["evaluation"]
    assert all(w["label"] == "normal" for w in normal)
    for name in FEATURES:
        for side, ws in (("normal", normal), ("attack", sp["attack"])):
            got = sum(w["values"][name] != -1 for w in ws)
            want = r["feature_presence"][side][name]
            assert (got, len(ws)) == (want["present"], want["n"]), (app, name, side, got, want)


def render(app):
    r = P.load_results(app)
    crosscheck(app, r)
    wc, ar = r["window_counts"], r["attack_requests"]
    L = [f"### {app}", "",
         f"- window 수: train {wc['train']} / cal {wc['calibration']} / eval {wc['evaluation']} / 공격(라벨) {wc['attack_labelled']} (공격구간 전체 window {wc['attack']})",
         f"- 공격 요청: 재생 {ar['replayed']} (attack 라벨 {ar['label_attack']}, unverified {ar['label_unverified']}), 토큰없음(anonymous) {ar['anonymous_no_token']} → **window 불가**, 인증 {ar['authenticated']}, 공격 window 포함 {ar['in_attack_windows']}; unknown 재생 {ar['unknown_replayed']}",
         f"- 상태코드 분포 원본 {ar['status_original_vs_replayed']['original']} vs 재생 {ar['status_original_vs_replayed']['replayed']}",
         f"- 채택 컬럼(Track A): {', '.join(r['columns']['track_A'])}", f"- Track B == Track A: {r['track_B_equals_A']}", "",
         "| 피처 | 정상 present | 공격 present | 공격 missing 사유 |", "|---|---:|---:|---|"]
    fp = r["feature_presence"]
    for name, v in fp["attack"].items():
        n = fp["normal"][name]
        L.append(f"| {name} | {pct(n['rate'])} ({n['present']}/{n['n']}) | {pct(v['rate'])} ({v['present']}/{v['n']}) | {v['missing_reasons'] or '-'} |")
    L += ["", "| 변형 | 임계 | 임계값 | eval FPR (95%CI) | 공격 recall (95%CI) | 탐지/공격 window |", "|---|---|---:|---|---|---|"]
    for name, t in r["tracks"].items():
        for thr in ("fp5", "fp10", "max_cal"):
            x = t[thr]
            L.append(f"| {name} | {thr} | {x['threshold']:.4f} | {pct(x['eval_fpr'])} {x['eval_fpr_ci95']} | {pct(x['attack_recall'])} {x['attack_recall_ci95']} | {x['attack_detected']}/{x['attack_n']} |")
    L += ["", "공격 basis별 recall (Track A, fp5): " + ", ".join(f"{b} {v['detected']}/{v['windows']}" for b, v in r["tracks"]["A"]["fp5"]["by_basis"].items()),
          "", f"무결성/누수 assert: **{'전부 통과' if r['all_assertions_passed'] else '실패 있음'}** ({sum(c['passed'] for c in r['leakage_assertions'])}/{len(r['leakage_assertions'])})", ""]
    return "\n".join(L)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(render(a) for a in P.APPS))
