"""Select exactly one first-stage analyzer, then apply the bounded handoff contract."""
from __future__ import annotations

from .handoff import handoff


def screen(frame: dict, stages: dict, *, selected: str, backend=None, config=None) -> dict:
    """Selection path, unlike the research comparison which intentionally runs all methods.

    Caller owns the optional backend lifetime. No fallback or unselected method
    is executed, and no authorization policy is needed to screen traffic.
    """
    if selected not in stages:
        raise ValueError("unknown first-stage selector")
    first = stages[selected].predict(frame)
    return {"schema_version": "screening-handoff-v0", "selected": selected,
            **handoff(first, analysis_id=frame.get("case_id"), backend=backend, config=config)}
