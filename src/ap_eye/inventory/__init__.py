"""API inventory: link the API spec with observed traffic by API ID."""

from __future__ import annotations

from .openapi import read_spec
from .traffic import template_pattern


def endpoint_inventory(spec: dict, traffic: dict) -> list[dict]:
    inventory = []
    observed = traffic["sample_request"]
    operations, _failures = read_spec(spec)
    for operation in operations:
        path, method = operation["path"], operation["method"]
        matched = observed["method"].upper() == method and template_pattern(path).fullmatch(observed["path"]) is not None
        inventory.append({"api_id": f"{method} {path}", "source": ["openapi"] + (["traffic"] if matched else []), "observed": matched})
    return inventory
