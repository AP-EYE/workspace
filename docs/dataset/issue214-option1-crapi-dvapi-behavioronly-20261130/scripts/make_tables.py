"""Render the result tables of README.md from data/<app>/results.json + bola_detail.json, and cross-check them against windows.json.

    C:/Python314/python.exe scripts/make_tables.py            # prints the markdown tables used in README.md
Cross-checks (assert): feature presence counts recomputed from windows.json (-1 == missing) equal results.json; split sizes equal
window_counts; every normal split window is label=normal; bola_detail.json == results.json["bola"]; the two owner features are
present in 0 windows (the structural reason the owner-aware gate FAILED).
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
    for name in ("owner_other_ratio", "sequential_owner_count"):
        assert sum(w["values"][name] != -1 for w in normal + sp["attack"]) == 0, (app, name)


def render_bola(app, r):
    b = P.load_bola(app)
    assert b == r["bola"], "bola_detail.json drifted from results.json['bola']"
    L = ["#### 진짜 BOLA 요청 자체의 탐지 (소표본)", "",
         f"- 원본 라벨 cross-account {b['source_label_cross_account']}행 = 인증 {b['authenticated_cross']} + 무인증 대조 {b['anonymous_control']}; "
         f"채점 요청 {b['scored_requests']}, 고유 window {b['unique_scored_windows']}, 재생에서 피해자 데이터 노출 확인 {b['replay_exposure_confirmed']}/{b['authenticated_cross']}", "",
         "| 임계(Track A) | 탐지 요청/채점 요청 | exact Clopper–Pearson 95% | 탐지 고유 window/고유 window |", "|---|---|---|---|"]
    for thr in ("fp5", "fp10", "max_cal"):
        L.append(f"| {thr} | {b['detected_requests'][thr]}/{b['scored_requests']} | {b['request_ci_clopper_pearson'][thr]} | {b['unique_window_detected'][thr]}/{b['unique_scored_windows']} |")
    L += ["", "| source run | actor→owner | 원본 outcome(status) | 재생 status | 노출 확인 | window 요청 수 | A score | fp5 | fp10 |", "|---|---|---|---:|---|---:|---:|---|---|"]
    for x in b["rows"]:
        d = x.get("detected") or {}
        L.append(f"| {x['source_run']} | {x['actor_to_owner']} | {x['original_outcome']}({x['original_status']}) | {x['replayed_status']} | "
                 f"{x['replay_exposure_confirmed']} | {x.get('window_requests', '-')} | {x.get('score', '-')} | {d.get('fp5', '-')} | {d.get('fp10', '-')} |")
    return L + [""]


def render(app):
    r = P.load_results(app)
    crosscheck(app, r)
    wc, ar = r["window_counts"], r["attack_requests"]
    L = [f"### {app}", "",
         f"- window 수: train {wc['train']} / cal {wc['calibration']} / eval {wc['evaluation']} / 공격(라벨) {wc['attack_labelled']} (공격구간 전체 window {wc['attack']})",
         f"- 공격 요청: 재생 {ar['attempted']}/{ar['expected']} (attack 라벨 {ar['label_attack']}, unverified {ar['label_unverified']}), 토큰없음(anonymous) {ar['anonymous_no_token']} → **window 불가**, 인증 {ar['authenticated']}, 채점된 공격 window 포함 {ar['in_scored_attack_windows']}; unknown 재생 {ar['unknown_replayed']}",
         f"- basis별 재생 수: {ar['by_basis']}",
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
    for thr in ("fp5", "fp10"):
        L += ["", f"공격 basis별 recall (Track A, {thr}; window 중복 가능, 합계≠전체): " + ", ".join(f"{b} {v['detected']}/{v['windows']}" for b, v in r["tracks"]["A"][thr]["by_basis"].items())]
    L += ["", f"무결성/누수 assert: **{'전부 통과' if r['all_assertions_passed'] else '실패 있음'}** ({sum(c['passed'] for c in r['leakage_assertions'])}/{len(r['leakage_assertions'])})", ""]
    return "\n".join(L + render_bola(app, r))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(render(a) for a in P.APPS))
