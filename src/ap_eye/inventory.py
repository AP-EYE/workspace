"""API inventory: link the API spec with observed traffic by API ID."""

from __future__ import annotations

import re


def endpoint_inventory(spec: dict, traffic: dict) -> list[dict]:
    inventory = []
    observed = traffic["sample_request"]
    for path, methods in spec["paths"].items():
        escaped_path = re.escape(path).replace(r"\{", "{").replace(r"\}", "}")
        pattern = "^" + re.sub(r"\{[^/{}]+\}", r"[^/]+", escaped_path) + "$"
        for method in methods:
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            matched = observed["method"].upper() == method.upper() and re.fullmatch(pattern, observed["path"]) is not None
            inventory.append({"api_id": f"{method.upper()} {path}", "source": ["openapi"] + (["traffic"] if matched else []), "observed": matched})
    return inventory
