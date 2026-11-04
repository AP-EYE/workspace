"""Manual check (#95): run the model connector against a real local Ollama.

Not a unit test — it needs Ollama running and the configured model pulled. The unit tests
(``test_model_connector``) cover behaviour without a network. Run from ``src``:

    python -m ap_eye.tests.run_model_integration

It feeds one synthetic anomaly summary and prints the connector result. If Ollama is down the
connector returns status ``unavailable`` (not an exception), which is the intended degraded path.
"""

import json

from ap_eye.model import analyze_anomaly, build_summary, load_config

ANOMALY = {
    "api_id": "GET /api/records/{id}", "duration_seconds": 300, "alert": True,
    "signals": {
        "many_objects": {"matched": True,
                         "observed": {"distinct_ids": 20, "distinct_ratio": 1.0},
                         "limits": {"distinct_ids_high": 6, "distinct_ratio_high": 0.4}},
        "denials": {"matched": True,
                    "observed": {"distinct_ids": 20, "error_ratio": 0.25},
                    "limits": {"distinct_ids_high": 6, "error_ratio_high": 0.1}},
    },
}


def main() -> None:
    config = load_config()
    print(f"backend={config['backend']} model={config['model']} endpoint={config['endpoint']}")
    result = analyze_anomaly(ANOMALY, analysis_id="manual-check", config=config)
    print(f"transfer_policy: {result['transfer_policy']}")
    if result["status"] == "ok":
        # ok일 때만 실제로 모델에 보냈다고 말할 수 있다. 같은 범위로 다시 만들어 보여준다.
        print("summary sent to the model (관측값·기준값·사유만):")
        print(json.dumps(build_summary(ANOMALY, data_scope=result["transfer_policy"]), ensure_ascii=False, indent=2))
    print(f"\nstatus: {result['status']}  model: {result['model']}  model_version: {result['model_version']}")
    print(f"analysis_id: {result['analysis_id']}  created_at: {result['created_at']}  "
          f"suggested_checks: {result['suggested_checks']}")
    print(f"meaning: {result['meaning']}")
    if result["status"] == "ok":
        print("\nexplanation (LLM 의심 설명, 판정 아님):")
        print(result["explanation"])
    else:
        print(f"error_code: {result['error_code']}")


if __name__ == "__main__":
    main()
