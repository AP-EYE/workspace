"""Strict evidence joins for the bounded #106 Memos experiment (no verdicts)."""

import json

from ap_eye.scanner.scopeweaver import TOOL_KEY, unwrap_result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def audit_worker(activity, events, receipts, run_id):
    """Join actual Worker calls/results, trusted adapter trace and target receipts.

    A model sentence, Finding, registration or manual /custom/test is insufficient.
    This experiment requires exactly two admitted reads, each with a unique join.
    """
    calls = [row for row in activity if row.get("kind") == "tool_use" and row.get("tool") == TOOL_KEY]
    results = [row for row in activity if row.get("kind") == "tool_result" and row.get("tool") == TOOL_KEY]
    require(len(calls) == len(results) == len(events) == 2, "Expected two Worker calls, results and adapter events")
    require(len({row["tool_use_id"] for row in calls}) == 2, "Repeated tool-call ID")
    require(len({row["tool_use_id"] for row in results}) == 2, "Repeated tool-result ID")
    require(len({event["request_id"] for event in events}) == 2, "Repeated adapter request ID")
    require(len({(row.get("worker"), row.get("intent_id")) for row in calls}) == 1,
            "Both reads must belong to the same Worker intent")
    matched, indexes = [], []
    for call, account, status in zip(calls, ("bob", "alice"), (200, 403)):
        require(call.get("worker", "").startswith("work#") and call.get("intent_id"), "Not a Worker intent call")
        selection = json.loads(call["detail"])
        require(selection == {"api_key": "detail", "object_id": "6", "account": account}, "Unexpected Worker selection")
        pair = [row for row in results if row["tool_use_id"] == call["tool_use_id"]]
        require(len(pair) == 1, "Missing matching tool result")
        result = pair[0]
        require(result["worker"] == call["worker"] and result["intent_id"] == call["intent_id"]
                and result["seq"] > call["seq"], "Result belongs to another Worker intent or precedes call")
        decoded = unwrap_result({"output": result["detail"], "is_error": result["is_error"]}, expected_account=account)
        require(decoded["adapter_status"] == 200 and decoded["transport_error"] is None, "Adapter did not return evidence")
        envelope = decoded["envelope"]
        execution = envelope["execution"]
        require(execution["run_id"] == run_id and execution["llm_used"] is True, "Wrong approval run or model provenance")
        trace = [event for event in events if event["request_id"] == execution["request_id"]]
        require(len(trace) == 1, "Returned request ID absent from adapter trace")
        event = trace[0]
        require(event["selection"] == selection and event["envelope"] == envelope and event["adapter_status"] == 200,
                "Worker result differs from the trusted adapter record")
        expected = {"account": account, "status": status, "record_id": 6 if account == "bob" else None,
                    "owner": "2" if account == "bob" else None, "error": None}
        require(envelope["evidence"] == expected, "Memos common evidence mismatch")
        require(len(event["target_indexes"]) == 1, "Expected exactly one target receipt per tool call")
        index = event["target_indexes"][0]
        require(type(index) is int and 1 <= index <= len(receipts), "Missing target receipt")
        require(receipts[index - 1] == {"method": "GET", "path": "/api/memo/6"}, "Wrong target method/path")
        indexes.append(index)
        matched.append({"worker": call["worker"], "intent_id": call["intent_id"], "tool_use_id": call["tool_use_id"],
                        "call_seq": call["seq"], "result_seq": result["seq"], "request_id": event["request_id"],
                        "target_receipt_index": index, "selection": selection, "adapter_status": 200,
                        "evidence": envelope["evidence"]})
    require(len(set(indexes)) == 2, "A target receipt was reused")
    terminals = [row for row in activity if row.get("worker") == calls[0]["worker"]
                 and row.get("intent_id") == calls[0]["intent_id"] and row["kind"] == "result"
                 and not row["is_error"] and row.get("input_tokens", 0) > 0 and row.get("output_tokens", 0) > 0
                 and row["seq"] > max(item["result_seq"] for item in matched)]
    require(bool(terminals), "Worker has not completed a model turn after receiving both tool results")
    return {"matched": matched, "worker_result_seq": terminals[-1]["seq"],
            "worker_usage": {key: terminals[-1][key] for key in ("input_tokens", "output_tokens")},
            "final_text_used_as_evidence": False, "verdict": "not_evaluated"}


def audit_controlled(case, rows, events, final):
    """Prove denials add no target requests, separately from real target 403."""
    if case in {"unapproved", "unavailable"}:
        require(len(rows) == 1 and rows[0]["transport_error"] == "adapter_transport_error", "Expected closed adapter")
        require(events == [] and final["requests_sent"] == 0 and final["target_indexes"] == [], "Closed adapter sent a target request")
        return
    require(len(rows) == len(events), "Missing controlled adapter events")
    expected_errors = {"out_of_scope": "guard_target_out_of_scope", "unknown_account": "account_not_approved",
                       "request_budget": "guard_request_budget_exceeded", "time-budget": "guard_time_budget_exceeded"}
    for row, event in zip(rows, events):
        require(row["selection"] == event["selection"] and row["envelope"] == event["envelope"]
                and row["adapter_status"] == event["adapter_status"], "Controlled result/trace mismatch")
        evidence = row["envelope"].get("evidence")
        label = row["case"]
        if label in {"owner", "reader"}:
            account, status = ("bob", 200) if label == "owner" else ("alice", 403)
            require(row["adapter_status"] == 200 and evidence["account"] == account and evidence["status"] == status
                    and evidence["error"] is None and len(event["target_indexes"]) == 1, "Controlled target response mismatch")
        else:
            error = evidence["error"] if evidence else row["envelope"]["error"]
            require(error == expected_errors[label] and row["adapter_status"] == (403 if label in {"out_of_scope", "unknown_account"} else 409),
                    "Boundary error was not preserved")
            require(event["target_indexes"] == [] and (evidence is None or evidence["status"] is None), "Denial manufactured target evidence")
    count = 2 if case == "controlled" else 0
    require(final["requests_sent"] == len(final["target_indexes"]) == count, "Controlled target count mismatch")
