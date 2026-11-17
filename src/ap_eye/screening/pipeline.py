"""Select exactly one first-stage analyzer, then apply the bounded handoff contract."""
from __future__ import annotations

from .stage2 import handoff_stage2


def screen(frame: dict, stages: dict, *, selected: str, backend=None, config=None, evidence=()) -> dict:
    """Selection path, unlike the research comparison which intentionally runs all methods.

    Caller owns an injected backend lifetime; otherwise stage2 uses its configured
    local Ollama backend. No unselected first-stage method is executed, and no
    authorization policy is needed to screen traffic.
    """
    if selected not in stages:
        raise ValueError("unknown first-stage selector")
    first = stages[selected].predict(frame)
    return {"selected": selected,
            **handoff_stage2(first, analysis_id=frame.get("case_id"), backend=backend, config=config, evidence=evidence)}
