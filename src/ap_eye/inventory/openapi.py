"""명세 가져오기: OpenAPI 3.x, Swagger 2.0 문서(dict)를 인벤토리 레코드로 바꾼다.

API마다 method, 기본 경로가 붙은 path, schema(parameters, request_body)를 만든다.
읽지 못한 참조는 API를 버리지 않고 실패 목록에 따로 남긴다.
"""

from __future__ import annotations

import datetime
import json
from urllib.parse import urlparse

import yaml

from .store import list_apis, record_change, refresh_status, remove_source, upsert_api
from .traffic import adopt_traffic

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

# 남이 준 명세가 프로세스를 멈추지 못하게 하는 한도. 실제 명세(wger 256개 API)는 한참 아래다
MAX_DEPTH = 200
MAX_NODES = 1_000_000


def _json_data(node, depth: int = 0, budget: list | None = None, path: tuple = ()):
    """YAML 결과를 JSON 자료형으로 맞춘다: 날짜는 문자열, 숫자 키(200 등)는 문자열 키.

    자기 참조 별칭, 너무 깊은 중첩, 별칭으로 부풀린 문서는 ValueError로 거부한다.
    """
    budget = budget if budget is not None else [MAX_NODES]
    budget[0] -= 1
    if budget[0] < 0 or depth > MAX_DEPTH:
        raise ValueError("spec is too large or too deeply nested")
    if isinstance(node, (dict, list)):
        if id(node) in path:
            raise ValueError("spec contains a self-referencing YAML alias")
        path = path + (id(node),)
        if isinstance(node, dict):
            return {str(key): _json_data(value, depth + 1, budget, path) for key, value in node.items()}
        return [_json_data(item, depth + 1, budget, path) for item in node]
    if isinstance(node, (datetime.date, datetime.datetime)):
        return node.isoformat()
    return node


def parse_spec(text: str) -> dict:
    """명세 문서 텍스트(JSON 또는 YAML) → dict.

    YAML은 safe_load만 쓴다. 남이 준 명세 파일이 파이썬 객체를 만들거나 코드를 실행하지 못하게 한다.
    """
    try:
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            doc = _json_data(yaml.safe_load(text))
    except yaml.YAMLError as error:
        raise ValueError(f"spec is neither JSON nor safe YAML: {error}") from error
    except RecursionError as error:
        raise ValueError("spec is too deeply nested") from error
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
    prefix = prefix.strip("/")
    return "/" + prefix if prefix else ""


class _Resolver:
    """문서 안의 참조(``#/...``)를 따라가 펼친다. 실패 사유는 ``errors``에 모은다."""

    def __init__(self, doc: dict) -> None:
        self.doc = doc
        self.errors: list[str] = []
        self.budget = MAX_NODES  # 참조가 갈라지며 이어지면 펼친 크기가 지수적으로 커진다

    def lookup(self, ref: str):
        node = self.doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def follow(self, node):
        """참조 하나만 따라간다 (경로 항목용). 따라갈 수 없으면 None."""
        ref = node.get("$ref")
        if not isinstance(ref, str):
            return node
        if not ref.startswith("#/"):
            self.errors.append(f"external $ref not supported: {ref}")
            return None
        target = self.lookup(ref)
        if not isinstance(target, dict):
            self.errors.append(f"unresolved $ref: {ref}")
            return None
        return target

    def resolve(self, node, seen: tuple = (), depth: int = 0):
        self.budget -= 1
        if self.budget < 0 or depth > MAX_DEPTH:
            if "schema too large to expand" not in self.errors:
                self.errors.append("schema too large to expand")
            return node
        if isinstance(node, list):
            return [self.resolve(item, seen, depth + 1) for item in node]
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
            return self.resolve(target, seen + (ref,), depth + 1)
        return {key: self.resolve(value, seen, depth + 1) for key, value in node.items()}


def _merge_parameters(path_level: list, operation_level: list) -> list:
    # 같은 (name, in)이면 operation 쪽이 path 쪽을 덮어쓴다 (OpenAPI 규칙).
    # 펼치지 못한 참조는 이름이 없으므로 참조 문자열로 구분해 모두 남긴다
    def key(p: dict) -> tuple:
        return (p.get("name"), p.get("in")) if "name" in p else ("$ref", p.get("$ref"))

    merged = {key(p): p for p in path_level}
    merged.update({key(p): p for p in operation_level})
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
        if not isinstance(item, dict):
            failures.append({"method": "", "path": full_path, "reason": "path item is not an object"})
            continue
        # 경로 항목 참조는 한 단계만 따라간다. 여기서 다 펼치면 아래에서 한 번 더 펼쳐 재귀 스키마가 더 풀린다
        resolver = _Resolver(doc)
        item = resolver.follow(item)
        if item is None:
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
            schema = {"parameters": [p for p in parameters if p.get("in") != "body"], "request_body": body}
            # 설명은 문자열일 때만 그대로 보존한다(HTML로 해석하거나 외부를 요청하지 않는다). 없으면 기존 schema 형식 그대로
            for key in ("summary", "description"):
                text = operation.get(key)
                if isinstance(text, str) and text.strip():
                    schema[key] = text
            operations.append({"method": method.upper(), "path": full_path, "schema": schema})
            failures += [{"method": method.upper(), "path": full_path, "reason": reason} for reason in resolver.errors]
    return operations, failures


def import_spec(conn, doc: dict) -> list[dict]:
    """명세의 API를 저장소에 넣고 실패 목록을 돌려준다.

    이전에 가져온 명세와 비교해 추가·변경·삭제를 이력(#72)에 남긴다. 이번 명세에 없는 API는 openapi 출처를 뺀다.
    """
    operations, failures = read_spec(doc)
    with conn.transaction():  # 중간에 실패하면 일부만 들어가지 않게 한 번에 넣는다
        before = {row["api_id"]: row["schema"] for row in list_apis(conn) if "openapi" in row["sources"]}
        after = set()
        for operation in operations:
            # ponytail: 호스트 없이 넣는다. 트래픽도 호스트를 빼고 대조한다(#71)
            key = upsert_api(conn, operation["method"], operation["path"], "openapi", schema=operation["schema"])
            after.add(key)
            if key not in before:
                record_change(conn, key, "added", "openapi")
            elif before[key] != operation["schema"]:
                record_change(conn, key, "changed", "openapi", {"before": before[key], "after": operation["schema"]})
        for key in sorted(before.keys() - after):
            remove_source(conn, key, "openapi")
            record_change(conn, key, "removed", "openapi")
        adopt_traffic(conn)  # 명세보다 먼저 들어온 트래픽 행을 명세 템플릿으로 합친다(#71)
        refresh_status(conn)
    return failures
