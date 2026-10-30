"""API inventory: link the API spec with observed traffic by API ID."""

from __future__ import annotations

import re

from .openapi import read_spec


def endpoint_inventory(spec: dict, traffic: dict) -> list[dict]:
    inventory = []
    observed = traffic["sample_request"]
    operations, _failures = read_spec(spec)
    for operation in operations:
        path, method = operation["path"], operation["method"]
        escaped_path = re.escape(path).replace(r"\{", "{").replace(r"\}", "}")
        pattern = "^" + re.sub(r"\{[^/{}]+\}", r"[^/]+", escaped_path) + "$"
        matched = observed["method"].upper() == method and re.fullmatch(pattern, observed["path"]) is not None
        inventory.append({"api_id": f"{method} {path}", "source": ["openapi"] + (["traffic"] if matched else []), "observed": matched})
    return inventory
