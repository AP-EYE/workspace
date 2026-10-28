"""명세 가져오기: OpenAPI 3.x, Swagger 2.0 문서(dict)를 인벤토리 레코드로 바꾼다.

API마다 method, 기본 경로가 붙은 path, schema(parameters, request_body)를 만든다.
읽지 못한 참조는 API를 버리지 않고 실패 목록에 따로 남긴다.
"""

from __future__ import annotations

import json
from urllib.parse import urlparse

import yaml

from .store import upsert_api

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def parse_spec(text: str) -> dict:
    """명세 문서 텍스트(JSON 또는 YAML) → dict.

    YAML은 safe_load만 쓴다. 남이 준 명세 파일이 파이썬 객체를 만들거나 코드를 실행하지 못하게 한다.
    """
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as error:
            raise ValueError(f"spec is neither JSON nor safe YAML: {error}") from error
    if not isinstance(doc, dict):
        raise ValueError("spec document must be a mapping")
    return doc


def spec_version(doc: dict) -> str:
    if str(doc.get("swagger", "")) == "2.0":
        return "2.0"
    if str(doc.get("openapi", "")).startswith("3."):
        return "3"
    raise ValueError(f"unsupported spec version: swagger={doc.get('swagger')!r} openapi={doc.get('openapi')!r}")


def base_path(doc: dict, version: str) -> str:
    if version == "2.0":
        prefix = doc.get("basePath", "")
    else:
        # ponytail: 첫 번째 서버의 경로만 쓴다. 서버마다 경로가 다른 명세는 #71에서 다룬다
        servers = doc.get("servers") or [{}]
        prefix = urlparse(servers[0].get("url", "")).path
    return prefix.rstrip("/")


class _Resolver:
    """문서 안의 참조(``#/...``)를 따라가 펼친다. 실패 사유는 ``errors``에 모은다."""

    def __init__(self, doc: dict) -> None:
        self.doc = doc
        self.errors: list[str] = []

    def lookup(self, ref: str):
        node = self.doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def resolve(self, node, seen: tuple = ()):
        if isinstance(node, list):
            return [self.resolve(item, seen) for item in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str):
            if not ref.startswith("#/"):
                self.errors.append(f"external $ref not supported: {ref}")
                return node
            if ref in seen:
                return node  # 재귀 스키마(트리 등)는 정상이다. 참조를 그대로 남긴다
            target = self.lookup(ref)
            if target is None:
                self.errors.append(f"unresolved $ref: {ref}")
                return node
            return self.resolve(target, seen + (ref,))
        return {key: self.resolve(value, seen) for key, value in node.items()}


def _merge_parameters(path_level: list, operation_level: list) -> list:
    # 같은 (name, in)이면 operation 쪽이 path 쪽을 덮어쓴다 (OpenAPI 규칙)
    merged = {(p.get("name"), p.get("in")): p for p in path_level}
    merged.update({(p.get("name"), p.get("in")): p for p in operation_level})
    return list(merged.values())


def _request_body(operation: dict, parameters: list, version: str):
    if version == "2.0":
        body = [p for p in parameters if p.get("in") == "body"]
        return body[0].get("schema") if body else None
    content = (operation.get("requestBody") or {}).get("content") or {}
    media = content.get("application/json") or next(iter(content.values()), {})
    return media.get("schema")


def read_spec(doc: dict) -> tuple[list[dict], list[dict]]:
    """명세 → (API 목록, 실패 목록). 지원하지 않는 버전이면 ValueError."""
    version = spec_version(doc)
    prefix = base_path(doc, version)
    operations, failures = [], []
    for path, item in (doc.get("paths") or {}).items():
        full_path = prefix + path
        if "$ref" in item:
            resolver = _Resolver(doc)
            item = resolver.resolve(item)
            if resolver.errors:
                failures += [{"method": "", "path": full_path, "reason": reason} for reason in resolver.errors]
                continue
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            # 한 번만 펼친다. 두 번 펼치면 재귀 스키마가 한 단계 더 풀린다
            resolver = _Resolver(doc)
            operation = resolver.resolve(operation)
            parameters = _merge_parameters(resolver.resolve(item.get("parameters", [])), operation.get("parameters", []))
            body = _request_body(operation, parameters, version)
            operations.append({
                "method": method.upper(), "path": full_path,
                "schema": {"parameters": [p for p in parameters if p.get("in") != "body"], "request_body": body},
            })
            failures += [{"method": method.upper(), "path": full_path, "reason": reason} for reason in resolver.errors]
    return operations, failures


def import_spec(conn, doc: dict) -> list[dict]:
    """명세의 API를 저장소에 넣고 실패 목록을 돌려준다."""
    operations, failures = read_spec(doc)
    for operation in operations:
        # ponytail: 호스트 없이 넣는다. 명세의 서버 주소와 게이트웨이 Host 값을 맞추는 일은 #71에서 정한다
        upsert_api(conn, operation["method"], operation["path"], "openapi", schema=operation["schema"])
    return failures
