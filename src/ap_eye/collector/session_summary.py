"""세션 요약(#215): collector.session 이벤트를 32KB 이내 요약 포맷으로 정리·축약한다.

2차 LLM이 "정찰 → 인증 → 객체 조회 → 응답"의 순서와 연결 관계를 읽을 수 있도록
흐름(flow), 로그인 기반 행위자 식별자(actors), 같은 종류 객체 연결(from)을 남긴다.
쿼리 원문·이메일·원시 식별자/소유자 값은 요약에 남기지 않고 세션 내부 가명(A1, C1, V1)으로 치환한다.
"""

from __future__ import annotations

from collections import Counter
import datetime
import json
import math
import re
import sys
from urllib.parse import parse_qsl

from ap_eye.collector.masking import stage2_prefix_previews_enabled, summarize_masked
from ap_eye.collector.session import es_search, group_session
from ap_eye.collector.value_relations import value_relations
from ap_eye.screening.ownership import (
    ANY_CONFIG,
    Ownership,
    other_evidence_config,
    load_ownership,
    login_identity,
    pointer_value,
    response_owners,
    self_identity,
)

SCHEMA = "ap-eye.session-summary/1"
MAX_BYTES = 32 * 1024
MAX_FLOW_RUNS = 32
MAX_PATH_LEN = 200
MAX_STR_LEN = 64
MAX_FIELDS = 8
MAX_LIST_IDS = 10
MAX_OMITTED_PATTERNS = 5
MAX_FIELD_DEPTH = 3
MAX_LIST_DEPTH = 2

ID_SEGMENT = re.compile(
    r"\d+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|"
    r"[0-9a-fA-F]{16,}|[A-Za-z0-9_-]{20,}"
)
AUTH_PATH = re.compile(
    r"(?i)(^|/)(login|logout|signin|sign-in|signup|register|auth|oauth2?|token|session)s?(/|$)"
)
CAMEL_ID = re.compile(r"([A-Za-z0-9]+)Id$")
HMAC_RE = re.compile(r"hmac:[A-Za-z0-9_.:-]+")

# 비교에 필요한 식별자·소유자·가시성/권한 상태 키만 남긴다(이메일 등 개인정보 제외)
FIELD_KEYWORDS = (
    "owner", "user", "creator", "author", "account",
    "role", "admin", "visib", "public", "private", "shared",
)
OWNER_FIELD_KEYWORDS = ("owner", "user", "creator", "author", "account")
OWNER_DETAIL_KEYS = (
    "owners", "owner_candidates", "owner_source", "owner_status",
    "owner_is_other", "owner_only", "read_access", "owner_list",
)
FLAG_KEYWORDS = ("role", "admin", "visib", "public", "private", "shared")
SAFE_FLAG_VALUES = frozenset({
    "public", "private", "protected", "internal", "shared", "workspace", "team", "org",
    "admin", "user", "member", "guest", "viewer", "analyst", "owner", "moderator", "staff",
    "true", "false",
})
# 오류 응답 본문의 봉투 키. 본문 전체가 이 키들뿐이면 객체 내용이 반환되지 않았다고 본다(#274 리뷰)
ERROR_ENVELOPE_KEYS = frozenset({
    "status", "statuscode", "error", "errors", "error_description", "message", "msg", "detail", "details",
    "code", "title", "type", "reason", "success", "timestamp", "path",
})
# #271: 쿼리에서 사용자를 가리켜 대상 객체를 고르는 키(예: DVAPI getNote?username=)
USER_REF_QUERY_KEYS = frozenset({"username", "user", "owner", "email"})
# 소유자·작성자 번호는 객체 ID와 뜻이 달라 from 객체 연결에서 제외한다
OWNER_LINK_EXCLUDED = ("owner", "creator", "author")
GENERIC_SEGMENTS = frozenset({
    "api", "v1", "v2", "v3", "v4", "data", "item", "items", "result", "results",
    "list", "record", "records", "object", "objects", "response", "payload",
    "body", "content", "meta", "auth", "login", "signin", "sign-in", "me",
})
# 비밀번호류는 식별자 fields에서 빼고, #295 실험에서만 별도 미리보기로 전달한다.
SECRET_LEAF = re.compile(r"(password|passwd|pwd|secret)$")
PHASE_DROP_RANK = {"recon": 0, "other": 1, "object": 2, "auth": 3}


def _byte_size(obj: dict) -> int:
    """stage2.prepare_input과 같은 기본 JSON 구분자 기준으로 UTF-8 바이트 수를 잰다."""
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _parse_time(value) -> datetime.datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid event time")
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _is_id_key(key: str) -> bool:
    lower = key.lower()
    return lower == "id" or lower.endswith("_id") or bool(CAMEL_ID.search(key))


def _is_target_key(key: str) -> bool:
    lower = key.lower()
    if SECRET_LEAF.search(lower.replace("-", "").replace("_", "")):
        return False
    return (_is_id_key(key) or lower == "uid"
            or any(word in lower for word in FIELD_KEYWORDS))


def _is_flag_key(key: str) -> bool:
    lower = key.lower()
    return not _is_id_key(key) and any(word in lower for word in FLAG_KEYWORDS)


def _is_scalar(value) -> bool:
    if value is None or isinstance(value, (dict, list)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return isinstance(value, (str, int, float, bool))


def _singularize(name: str) -> str | None:
    cleaned = re.sub(r"[^a-z0-9]+", "", name.lower())
    if not cleaned or cleaned in GENERIC_SEGMENTS:
        return None
    if len(cleaned) > 3 and cleaned.endswith("ies"):
        cleaned = cleaned[:-3] + "y"
    elif len(cleaned) > 3 and cleaned.endswith(("ses", "xes", "ches", "shes")):
        cleaned = cleaned[:-2]
    elif len(cleaned) > 2 and cleaned.endswith("s") and not cleaned.endswith(("ss", "us", "is")):
        cleaned = cleaned[:-1]
    return None if cleaned in GENERIC_SEGMENTS else cleaned


def _id_key_kind(key: str) -> str | None:
    """키 이름에서 객체 종류를 뽑는다(예: user_id/userId -> 'user'). 소유자 키는 None."""
    lower = key.lower()
    if any(word in lower for word in OWNER_LINK_EXCLUDED):
        return None
    if lower.endswith("_id") and len(lower) > 3:
        return _singularize(lower[:-3].split("_")[-1])
    match = CAMEL_ID.search(key)
    if match:
        prefix = match.group(1)
        # camelCase 끝 단어만 취한다(예: targetOrderId -> Order)
        parts = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?=[A-Z]|$)", prefix)
        return _singularize(parts[-1]) if parts else None
    return None


def _is_owner_key(key: str) -> bool:
    lower = key.lower()
    return any(word in lower for word in OWNER_LINK_EXCLUDED)


def _field_object_kind(dot_key: str, endpoint_kind: str | None) -> str | None:
    """응답 필드가 가리키는 객체 종류를 정한다. 소유자/비-ID 필드는 None을 돌려 연결에서 뺀다."""
    parts = dot_key.split(".")
    leaf = parts[-1]
    if _is_owner_key(leaf):
        return None
    # #281: 쿼리 객체로 인정한 사용자 지칭 키(username 등)는 응답에서도 같은 'user' 종류로 연결한다
    if leaf.lower() in USER_REF_QUERY_KEYS:
        return "user"
    if not (_is_id_key(leaf) or leaf.lower() == "uid"):
        return None
    explicit = _id_key_kind(leaf)
    if explicit is not None:
        return explicit
    # bare 'id' / 'uid': 부모 키에서 종류를 찾고, 일반 래퍼(data 등)면 엔드포인트 종류를 쓴다
    for parent in reversed(parts[:-1]):
        if _is_owner_key(parent):
            return None
        kind = _singularize(parent)
        if kind is not None:
            return kind
    return endpoint_kind


def _list_object_kind(list_key: str, endpoint_kind: str | None) -> str | None:
    if list_key:
        for part in reversed(list_key.split(".")):
            if _is_owner_key(part):
                return None
            kind = _singularize(part)
            if kind is not None:
                return kind
    return endpoint_kind


def _sanitize_text(text: str, actor_aliases: dict[str, str], limit: int) -> str:
    cleaned = HMAC_RE.sub(lambda m: actor_aliases.get(m.group(0), "hmac"), text)
    return _truncate(cleaned, limit)


def _extract_object_template_and_kind(path: str, query: str) -> tuple[str | None, str, str | None, str | None]:
    """(raw_object_id, normalized_template_path, target_object_kind, endpoint_resource_kind)."""
    segments = path.split("/")
    obj_id = None
    obj_idx = None
    tpl_segments = []
    for idx, seg in enumerate(segments):
        if seg and ID_SEGMENT.fullmatch(seg):
            obj_id = seg
            obj_idx = idx
            tpl_segments.append("{id}")
        else:
            tpl_segments.append(seg)
    template = "/".join(tpl_segments)

    # 엔드포인트 리소스 종류: 경로의 마지막 비-ID 리소스 조각
    endpoint_kind = None
    for seg in reversed(segments):
        if seg and not ID_SEGMENT.fullmatch(seg):
            kind = _singularize(seg)
            if kind is not None:
                endpoint_kind = kind
                break

    target_kind = None
    if obj_id is not None and obj_idx is not None:
        for seg in reversed(segments[:obj_idx]):
            if seg and not ID_SEGMENT.fullmatch(seg):
                kind = _singularize(seg)
                if kind is not None:
                    target_kind = kind
                    break
    elif query:
        for key, value in parse_qsl(query.lstrip("?"), keep_blank_values=False):
            user_ref = key.lower() in USER_REF_QUERY_KEYS
            if (_is_id_key(key) or user_ref) and value and not value.startswith("hmac:") and value != "***":
                obj_id = value
                target_kind = "user" if user_ref else _id_key_kind(key) or endpoint_kind
                break

    return obj_id, template, target_kind, endpoint_kind


def _configured_path_object(path: str, template: str) -> tuple[str | None, str, str | None, str | None] | None:
    """Mask reviewed route parameters and use one terminal parameter as an object ID.

    The ownership rule already matched the request. Only one placeholder at the path end identifies
    an object; nested or multiple placeholders stay unknown. Every reviewed placeholder is still
    replaced in the summary path so a string username cannot leak.
    """
    segments, template_segments = path.split("/"), template.split("/")
    placeholders = [
        (index, match.group(1))
        for index, segment in enumerate(template_segments)
        if (match := re.fullmatch(r"\{([^{}]+)\}", segment))
    ]
    if len(segments) != len(template_segments) or not placeholders:
        return None
    placeholder_positions = {position for position, _ in placeholders}
    if any(template_segment != segment for position, (segment, template_segment) in enumerate(
            zip(segments, template_segments)) if position not in placeholder_positions):
        return None
    normalized_segments = list(template_segments)
    for position, _ in placeholders:
        normalized_segments[position] = "{id}"
    normalized = "/".join(normalized_segments)
    fixed = [segment for segment in template_segments if segment and not re.fullmatch(r"\{[^{}]+\}", segment)]
    endpoint_kind = next((kind for segment in reversed(fixed) if (kind := _singularize(segment))), None)
    if len(placeholders) != 1 or placeholders[0][0] != len(template_segments) - 1:
        return None, normalized, None, endpoint_kind
    index, name = placeholders[0]
    value = segments[index]
    if not value or value == "***" or value.startswith("hmac:"):
        return None, normalized, None, endpoint_kind
    target_kind = "user" if name.lower() in USER_REF_QUERY_KEYS else _singularize(name) or endpoint_kind
    return value, normalized, target_kind, endpoint_kind


def _issued_actor(node, actor_aliases: dict[str, str]) -> str | None:
    """collector.session._issued와 같은 규칙으로 응답 본문에서 발급된 actor 별칭을 찾는다."""
    if isinstance(node, dict):
        for key, value in node.items():
            if (key.lower().replace("_", "").endswith("token")
                    and isinstance(value, str) and value.startswith("hmac:")):
                return actor_aliases.get(value)
            nested = _issued_actor(value, actor_aliases)
            if nested:
                return nested
    elif isinstance(node, list):
        for item in node:
            nested = _issued_actor(item, actor_aliases)
            if nested:
                return nested
    return None


def _has_issued_token(node) -> bool:
    if isinstance(node, dict):
        return any(
            (key.lower().replace("_", "").endswith("token")
             and isinstance(value, str) and value.startswith("hmac:"))
            or _has_issued_token(value)
            for key, value in node.items()
        )
    return isinstance(node, list) and any(_has_issued_token(item) for item in node)


def _pointer_to_dot_key(pointer: str) -> str:
    if not pointer or not pointer.startswith("/"):
        return ""
    tokens = [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]
    return ".".join(token for token in tokens if token)


def _issued_cookie_actor(set_cookie, actor_aliases: dict[str, str]) -> str | None:
    if not isinstance(set_cookie, dict):
        return None
    for name, val in set_cookie.items():
        if isinstance(name, str) and name and isinstance(val, str) and val.startswith("hmac:"):
            alias = actor_aliases.get(f"{name}={val}")
            if alias:
                return alias
    return None


def _extract_name_owners(raw_resp_fields: dict[str, object]) -> list[object]:
    """설정이 없는 API에서 필드 이름 목록 기반으로 응답 소유자 후보 값을 뽑는다."""
    found: list[object] = []
    seen_text: set[str] = set()
    for dot_key, val in raw_resp_fields.items():
        if dot_key.startswith("/") or isinstance(val, bool) or (isinstance(val, str) and val.startswith("hmac:")):
            continue
        parts = dot_key.split(".")
        leaf = parts[-1]
        leaf_low = leaf.lower()
        if _is_flag_key(leaf) or "useragent" in leaf_low.replace("_", "").replace("-", ""):
            continue
        if leaf_low in ("username", "user_name"):
            parent = ".".join(parts[:-1])
            has_sibling_id = any(
                (k.rsplit(".", 1)[0] if "." in k else "") == parent
                and k.rsplit(".", 1)[-1].lower() in ("id", "uid")
                for k in raw_resp_fields
                if not k.startswith("/")
            )
            if has_sibling_id:
                continue
        matches_leaf = any(word in leaf_low for word in OWNER_FIELD_KEYWORDS)
        matches_parent_id = (_is_id_key(leaf) or leaf_low == "uid") and any(
            any(word in part.lower() for word in OWNER_FIELD_KEYWORDS) for part in parts[:-1]
        )
        if not (matches_leaf or matches_parent_id):
            continue
        text = str(val)
        if text not in seen_text:
            seen_text.add(text)
            found.append(val)
    return found


def _merge_clipped_fields(
    raw_fields: dict[str, object],
    priority_all: dict[str, object],
    limit: int = MAX_FIELDS,
) -> dict[str, object]:
    """기존 필드 순서를 유지하면서 설정 기반 우선 키가 MAX_FIELDS 안에 반드시 남게 합친다."""
    if not priority_all:
        return dict(list(raw_fields.items())[:limit])
    priority_items = list(priority_all.items())[:limit]
    priority_map = dict(priority_items)
    non_priority_slots = max(0, limit - len(priority_map))
    merged: dict[str, object] = {}
    for key, value in raw_fields.items():
        if key in priority_map:
            merged[key] = priority_map[key]
        elif non_priority_slots > 0:
            merged[key] = value
            non_priority_slots -= 1
    for key, value in priority_items:
        if key not in merged and len(merged) < limit:
            merged[key] = value
    return merged


def _extract_fields(content) -> dict[str, object]:
    """dict를 깊이 3까지 돌며 비교에 필요한 스칼라 원시값을 모두 뽑는다(아직 가명화·자르기 전)."""
    if not isinstance(content, dict):
        return {}
    found: dict[str, object] = {}

    def walk(node: dict, prefix: str, depth: int) -> None:
        for key, value in node.items():
            if not isinstance(key, str) or not key:
                continue
            dot = f"{prefix}.{key}" if prefix else key
            if _is_scalar(value):
                if _is_target_key(key) and value != "***":
                    found[dot] = value
            elif isinstance(value, dict) and depth < MAX_FIELD_DEPTH:
                walk(value, dot, depth + 1)

    walk(content, "", 1)
    return found


def _error_only(node, enveloped: bool = False) -> bool:
    """본문 전체가 오류 봉투 키(중첩 포함)와 그 아래 스칼라 값뿐인지. 다른 키가 하나라도 있으면 내용이 있을 수 있다.

    스칼라는 오류 봉투 키 아래에 있을 때만 오류 내용으로 본다. ["PRIVATE-NOTE"]처럼 봉투 밖 문자열은 내용이다.
    """
    if isinstance(node, dict):
        return all(isinstance(key, str) and key.lower() in ERROR_ENVELOPE_KEYS and _error_only(value, True)
                   for key, value in node.items())
    if isinstance(node, list):
        return all(_error_only(item, enveloped) for item in node)
    return enveloped and (_is_scalar(node) or node is None)


def _item_id(item: dict):
    """목록 항목(dict)에서 'id'(없으면 소유자가 아닌 첫 식별자 키) 원시값을 뽑는다."""
    for key in item:
        if isinstance(key, str) and key == "id" and _is_scalar(item[key]) and not isinstance(item[key], bool):
            return item[key]
    for key in item:
        if isinstance(key, str) and key.lower() == "id" and _is_scalar(item[key]) and not isinstance(item[key], bool):
            return item[key]
    for key, value in item.items():
        if (isinstance(key, str) and _is_id_key(key) and not _is_owner_key(key)
                and _is_scalar(value) and not isinstance(value, bool)):
            return value
    return None


def _extract_list(content) -> tuple[str | None, int, list]:
    """content 또는 깊이 2 안의 첫 dict 리스트에서 (key, count, 전체 raw ids)를 뽑는다."""
    target_key = None
    target_list = None

    if isinstance(content, list):
        target_key = ""
        target_list = content
    elif isinstance(content, dict):
        queue: list[tuple[dict, str, int]] = [(content, "", 1)]
        while queue and target_list is None:
            node, prefix, depth = queue.pop(0)
            for key, value in node.items():
                if not isinstance(key, str):
                    continue
                dot = f"{prefix}.{key}" if prefix else key
                if isinstance(value, list) and any(isinstance(elem, dict) for elem in value):
                    target_key = dot
                    target_list = value
                    break
                if isinstance(value, dict) and depth < MAX_LIST_DEPTH:
                    queue.append((value, dot, depth + 1))

    if target_list is None:
        return None, 0, []

    all_ids = []
    for elem in target_list:
        if isinstance(elem, dict):
            val = _item_id(elem)
            if val is not None:
                all_ids.append(val)
    return target_key, len(target_list), all_ids


class _ValuePseudonyms:
    """세션 안에서 같은 비교 값(객체 ID·소유자·사용자)에 같은 가명(V1, V2, …)을 붙인다."""

    def __init__(self, actor_aliases: dict[str, str]) -> None:
        self._actor_aliases = actor_aliases
        self._values: dict[str, str] = {}

    def alias(self, value) -> str:
        text = str(value)
        # 인증 지문은 A#로, 게이트웨이의 사용자·소유자 지문은 다른 값처럼 V#로 구분한다(#282 리뷰)
        if text in self._actor_aliases:
            return self._actor_aliases[text]
        if text not in self._values:
            self._values[text] = f"V{len(self._values) + 1}"
        return self._values[text]

    def field_value(self, dot_key: str, value):
        leaf = dot_key.rsplit(".", 1)[-1]
        if isinstance(value, bool):
            return value
        if _is_flag_key(leaf) and isinstance(value, str):
            norm = value.strip().lower()
            if norm in SAFE_FLAG_VALUES:
                return norm
        return self.alias(value)


def _validate_events(events: list[dict]) -> list[datetime.datetime]:
    if not isinstance(events, list):
        raise ValueError("events must be a list of dicts")
    times = []
    for idx, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError(f"event {idx} must be a dict")
        times.append(_parse_time(event.get("time")))
        method = event.get("method")
        path = event.get("path")
        status = event.get("status")
        if not isinstance(method, str) or not method.strip():
            raise ValueError(f"event {idx} missing method")
        if not isinstance(path, str) or not path.startswith("/"):
            raise ValueError(f"event {idx} missing path")
        if isinstance(status, bool) or not isinstance(status, int):
            raise ValueError(f"event {idx} missing status")
    return times


def _find_from(index: int, obj_id: str, target_kind: str | None,
               raw_resp_records: list[tuple[dict, str | None, list, str | None]]) -> dict | None:
    """앞선 응답에서 같은 종류(target_kind)의 객체 ID가 확인될 때만 가장 가까운 이벤트를 연결한다."""
    if not target_kind:
        return None
    for prev_idx in range(index - 1, -1, -1):
        fields, list_key, list_ids, prev_endpoint_kind = raw_resp_records[prev_idx]
        for key, value in fields.items():
            if isinstance(value, bool) or str(value) != obj_id:
                continue
            if _field_object_kind(key, prev_endpoint_kind) == target_kind:
                return {"seq": prev_idx + 1, "field": key}
        if list_key is not None and _list_object_kind(list_key, prev_endpoint_kind) == target_kind:
            for value in list_ids:
                if not isinstance(value, bool) and str(value) == obj_id:
                    return {"seq": prev_idx + 1, "field": f"{list_key}[]" if list_key else "[]"}
    return None


def _build_flow(phases: list[str]) -> tuple[list[list], bool]:
    runs: list[list] = []
    for phase in phases:
        if runs and runs[-1][0] == phase:
            runs[-1][1] += 1
        else:
            runs.append([phase, 1])
    if len(runs) > MAX_FLOW_RUNS:
        return runs[:MAX_FLOW_RUNS], True
    return runs, False


def _build_omitted(total: int, kept_indices: set[int], meta: list[dict]) -> list[dict]:
    groups = []
    start = None
    for idx in range(total):
        if idx not in kept_indices:
            if start is None:
                start = idx
        elif start is not None:
            groups.append((start, idx - 1))
            start = None
    if start is not None:
        groups.append((start, total - 1))

    result = []
    for lo, hi in groups:
        phase_counts = Counter(meta[i]["phase"] for i in range(lo, hi + 1))
        pattern_counts = Counter(meta[i]["pattern"] for i in range(lo, hi + 1))
        top_patterns = dict(
            sorted(pattern_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_OMITTED_PATTERNS]
        )
        result.append({
            "seq": [lo + 1, hi + 1],
            "count": hi - lo + 1,
            "phases": dict(phase_counts),
            "patterns": top_patterns,
        })
    return result


def _strip_event_details(item: dict) -> None:
    if any(item.get(side, {}).get("masked") or item.get(side, {}).get("masked_truncated") for side in ("req", "resp")):
        item["masked_omitted"] = True
    item.pop("req", None)
    resp = item.get("resp")
    if isinstance(resp, dict):
        resp.pop("fields", None)
        resp.pop("list", None)
        # Anchor ownership is required by session_facts, including owner_list
        # (a list containing only own items does not prove authorization).
        if not item.get("anchor"):
            for key in OWNER_DETAIL_KEYS:
                resp.pop(key, None)
        resp.pop("masked", None)
        resp.pop("masked_truncated", None)
        if not resp:
            item.pop("resp", None)


def summarize_session(events: list[dict], *, max_bytes: int = MAX_BYTES, ownership: Ownership | dict | None = None,
                      include_masked: bool = False, evidence_config=ANY_CONFIG) -> dict:
    """세션 이벤트 목록을 32KB(max_bytes) 이내 요약 딕셔너리로 축약한다."""
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    parsed_ownership = (
        None if ownership is None
        else ownership if isinstance(ownership, Ownership)
        else Ownership(ownership)
    )

    times = _validate_events(events)
    if not events:
        empty = {
            "schema_version": SCHEMA,
            "start": None,
            "anchor_seq": None,
            "counts": {"total": 0, "kept": 0, "phases": {}},
            "flow": [],
            "actors": {},
            "events": [],
            "omitted": [],
        }
        if _byte_size(empty) > max_bytes:
            raise ValueError("session summary budget too small")
        return empty

    # 1) 행위자·클라이언트 별칭을 첫 등장 순서대로 고정 부여해 hmac 원문이 요약에 나오지 않게 한다
    actor_aliases: dict[str, str] = {}
    client_aliases: dict[tuple[str, str], str] = {}
    for event in events:
        actor = event.get("actor")
        if isinstance(actor, str) and actor and actor not in actor_aliases:
            actor_aliases[actor] = f"A{len(actor_aliases) + 1}"
        cip = event.get("client_ip") or ""
        cua = event.get("user_agent") or ""
        if (cip or cua) and (cip, cua) not in client_aliases:
            client_aliases[(cip, cua)] = f"C{len(client_aliases) + 1}"

    pseudonyms = _ValuePseudonyms(actor_aliases)
    start_dt = times[0]
    start_str = events[0]["time"]
    anchor_seqs: list[int] = []
    configured_identity: dict[str, str] = {}
    configured_login_failed_seqs: set[int] = set()
    configured_login_idxs: set[int] = set()

    raw_resp_records: list[tuple[dict, str | None, list, str | None]] = []
    meta: list[dict] = []
    full_items: list[dict] = []

    for idx, event in enumerate(events):
        seq = idx + 1
        t_sec = int((times[idx] - start_dt).total_seconds())
        method = event["method"].upper()
        raw_path = event["path"]
        raw_query = event.get("query") or ""
        if not isinstance(raw_query, str):
            raw_query = ""
        status = event["status"]
        basis = event.get("basis") or None
        is_anchor = bool(event.get("anchor"))
        if is_anchor:
            anchor_seqs.append(seq)

        actor_raw = event.get("actor")
        actor_alias = actor_aliases.get(actor_raw) if isinstance(actor_raw, str) and actor_raw else None
        cip = event.get("client_ip") or ""
        cua = event.get("user_agent") or ""
        client_alias = client_aliases.get((cip, cua)) if (cip or cua) else None

        owner_rule = parsed_ownership.owner_rule(method, raw_path) if parsed_ownership else None
        obj_id, template, target_kind, endpoint_kind = _extract_object_template_and_kind(raw_path, raw_query)
        if owner_rule and owner_rule.path_template:
            configured_object = _configured_path_object(raw_path, owner_rule.path_template)
            if configured_object is not None:
                if obj_id is None:
                    obj_id, template, target_kind, endpoint_kind = configured_object
                else:
                    # Keep the selected object and mask reviewed parameters independently.
                    template = "/".join(
                        "{id}" if reviewed == "{id}" else segment
                        for segment, reviewed in zip(template.split("/"), configured_object[1].split("/"))
                    )
        safe_template = _sanitize_text(template, actor_aliases, MAX_PATH_LEN)
        safe_obj = pseudonyms.alias(obj_id) if obj_id is not None else None

        resp_part = event.get("response") if isinstance(event.get("response"), dict) else {}
        resp_content = resp_part.get("content")
        issues = _issued_actor(resp_content, actor_aliases)
        has_token = _has_issued_token(resp_content)

        if basis == "login" or has_token or AUTH_PATH.search(raw_path):
            phase = "auth"
        elif basis in ("ip", "connection") or not actor_alias:
            phase = "recon"
        elif obj_id is not None:
            phase = "object"
        else:
            phase = "other"

        raw_resp_fields = _extract_fields(resp_content)
        other_config = other_evidence_config(event, evidence_config)
        configured_rule = parsed_ownership.login_rule(method, raw_path) if parsed_ownership else None
        configured_login = login_identity(event, configured_rule) if configured_rule and not other_config else None
        if configured_rule or other_config or not 200 <= status < 300:
            issues = None
        if other_config or (configured_rule is not None and configured_login is None):
            configured_login_failed_seqs.add(seq)
        if not other_config and configured_rule is None and 200 <= status < 300 and issues is None and (
                basis == "login" or AUTH_PATH.search(raw_path)):
            issues = _issued_cookie_actor(resp_part.get("set_cookie"), actor_aliases)
        # #281: a reviewed self endpoint names the requester when no logged login issued the token
        self_rule = parsed_ownership.self_rule(method, raw_path) if parsed_ownership and not configured_login else None
        if self_rule:
            configured_rule, configured_login = self_rule, self_identity(
                event, self_rule, evidence_config=evidence_config)
            issues = None
            if configured_login is None:
                configured_login_failed_seqs.add(seq)
        priority_id_fields: dict[str, object] = {}
        priority_flag_fields: dict[str, object] = {}
        if configured_login:
            credential, user_id = configured_login
            configured_identity[credential] = user_id
            configured_login_failed_seqs.discard(seq)
            issues = actor_aliases.get(credential)
            configured_login_idxs.add(idx)
            raw_resp_fields = {configured_rule.user: user_id, **raw_resp_fields}
            priority_id_fields[configured_rule.user] = user_id
        list_key, list_count, all_list_ids = _extract_list(resp_content)
        raw_resp_records.append((raw_resp_fields, list_key, all_list_ids, endpoint_kind))

        from_link = _find_from(idx, obj_id, target_kind, raw_resp_records) if obj_id is not None else None

        owners: list[str] = []
        owner_status: str | None = None
        if owner_rule:
            # Query owners and self identities are read locally, like stage 1.
            # Gateway-derived response owners must match the active evidence policy.
            if other_config and owner_rule.query is None:
                owners, owner_status = [], "other_config"
            else:
                owners, owner_status = response_owners(event, owner_rule)
            if (owner_rule.items is None and owner_rule.owner and owner_status == "ok" and owners
                    and resp_part.get("logged") == "full" and isinstance(resp_content, (dict, list))):
                owner_key = _pointer_to_dot_key(owner_rule.owner)
                if owner_key:
                    priority_id_fields[owner_key] = owners[0]
            if (owner_rule.items is None and owner_rule.visibility and 200 <= status <= 299
                    and resp_part.get("logged") == "full" and isinstance(resp_content, dict)):
                try:
                    vis_val = pointer_value(resp_content, owner_rule.visibility)
                except LookupError:
                    vis_val = None
                if isinstance(vis_val, str) and vis_val.strip().lower() in SAFE_FLAG_VALUES:
                    vis_key = _pointer_to_dot_key(owner_rule.visibility)
                    if vis_key and vis_key not in priority_id_fields:
                        priority_flag_fields[vis_key] = vis_val.strip().lower()

        priority_all = {**priority_id_fields, **priority_flag_fields}
        merged_resp_fields = _merge_clipped_fields(raw_resp_fields, priority_all, MAX_FIELDS)

        resp_dict: dict = {}
        if resp_part.get("bytes") is not None:
            resp_dict["bytes"] = resp_part["bytes"]
        if resp_part.get("logged"):
            resp_dict["logged"] = resp_part["logged"]
            # 본문이 없거나(게이트웨이 logged=empty) 전부 기록된 본문이 비었거나 오류 봉투뿐일 때만 "내용 없음"을 남긴다.
            # 전부 기록된 본문에 그 밖의 값이 있으면 "내용 있음"이다. 미수집·축약 본문은 판단하지 않는다
            if resp_part["logged"] == "empty" or resp_part["logged"] == "full" and (resp_part.get("bytes") == 0 or (
                    isinstance(resp_content, (dict, list)) and _error_only(resp_content))):
                resp_dict["content"] = "none"
            elif resp_part["logged"] == "full" and resp_content not in (None, ""):
                resp_dict["content"] = "present"
        clipped_resp_fields = {
            key: (
                pseudonyms.alias(val)
                if key in priority_id_fields
                else val
                if key in priority_flag_fields
                else pseudonyms.field_value(key, val)
            )
            for key, val in merged_resp_fields.items()
        }
        if clipped_resp_fields:
            resp_dict["fields"] = clipped_resp_fields
        if list_key is not None:
            resp_dict["list"] = {
                "key": list_key,
                "count": list_count,
                "ids": [pseudonyms.alias(v) for v in all_list_ids[:MAX_LIST_IDS]],
            }
        if issues:
            resp_dict["issues"] = issues
            if configured_login:
                resp_dict['identity_source'] = 'config'
                resp_dict['identity_user'] = pseudonyms.alias(configured_login[1])
        if owner_rule:
            own_raw = configured_identity.get(actor_raw) if isinstance(actor_raw, str) and actor_raw else None
            owner_is_other = (
                int(any(owner != own_raw for owner in owners))
                if (owners and own_raw is not None)
                else -1
            )
            unique_owners = list(dict.fromkeys(pseudonyms.alias(owner) for owner in owners))[:MAX_LIST_IDS]
            resp_dict.update(
                owners=unique_owners,
                owner_status=owner_status,
                owner_source='config',
                owner_is_other=owner_is_other,
            )
            # 게이트웨이는 본문을 버리고 소유자만 남긴다(logged=derived). 완전한 응답 본문에서 소유자를 읽었으면
            # 객체가 실제로 반환된 것이다. query 규칙의 소유자는 본문이 아니라 요청에서 오므로 제외한다
            if (resp_part.get("logged") == "derived" and owner_rule.query is None and owner_status == "ok" and owners
                    and "content" not in resp_dict):
                resp_dict["content"] = "present"
            if owner_rule.read_access is not None:
                resp_dict['read_access'] = owner_rule.read_access
                # Keep the legacy flag for older consumers. Only true has a
                # reviewed meaning; false remains an unknown legacy setting.
                resp_dict['owner_only'] = owner_rule.owner_only
                if owner_rule.items:
                    resp_dict['owner_list'] = True  # 소유자 없는 항목은 건너뛰므로 목록이 완전한지 모른다
        elif phase != "auth" and configured_login is None and 200 <= status <= 299 and resp_part.get("logged") in ("full", None):
            name_owners = _extract_name_owners(raw_resp_fields)
            if name_owners:
                resp_dict["owner_candidates"] = list(
                    dict.fromkeys(pseudonyms.alias(v) for v in name_owners)
                )[:MAX_LIST_IDS]
                resp_dict["owner_source"] = "name"
        if include_masked:
            resp_dict.update(summarize_masked(resp_part))

        req_part = event.get("request") if isinstance(event.get("request"), dict) else {}
        req_dict = summarize_masked(req_part, raw_query) if include_masked else {}
        if method != "GET":
            req_content = req_part.get("content")
            if isinstance(req_content, dict):
                raw_req_fields = _extract_fields(req_content)
                clipped_req_fields = {
                    key: pseudonyms.field_value(key, val)
                    for key, val in list(raw_req_fields.items())[:MAX_FIELDS]
                }
                if clipped_req_fields:
                    req_dict["fields"] = clipped_req_fields

        item: dict = {"seq": seq, "t": t_sec, "phase": phase}
        if basis:
            item["basis"] = basis
        if is_anchor:
            item["anchor"] = True
        if actor_alias:
            item["actor"] = actor_alias
        if client_alias:
            item["client"] = client_alias
        # #271: 인증 헤더·세션 쿠키가 있었는지만 남긴다(값은 남기지 않음). gateway._actor가 None이면 비로그인.
        item["auth"] = "present" if isinstance(actor_raw, str) and actor_raw else "none"
        item["method"] = method
        # 경로는 원시 객체 ID가 남지 않도록 정규화 템플릿을 쓰고, 쿼리 원문은 요약에 넣지 않는다
        item["path"] = safe_template
        if safe_obj is not None:
            item["object"] = safe_obj
        if from_link is not None:
            item["from"] = from_link
        item["status"] = status
        if resp_dict:
            item["resp"] = resp_dict
        if req_dict:
            item["req"] = req_dict

        full_items.append(item)
        meta.append({
            "phase": phase,
            "pattern": f"{method} {safe_template} {status}",
            "run_key": (phase, basis, actor_alias, client_alias, method, safe_template, status,
                        tuple(sorted(req_dict.get("masked", {}).items())),
                        tuple(sorted(resp_dict.get("masked", {}).items()))),
            "is_anchor": is_anchor,
            "from_idx": (from_link["seq"] - 1) if from_link else None,
        })

    anchor_seq = anchor_seqs[0] if anchor_seqs else None
    anchor_actor = full_items[anchor_seq - 1].get("actor") if anchor_seq is not None else None

    # 2) 설정으로 확인한 가장 최근 기록을 쓰고, 없으면 최초 발급 기록으로 연결한다.
    actors_summary: dict[str, dict] = {}
    first_seq_by_actor: dict[str, int] = {}
    issued_seq_by_actor: dict[str, int] = {}
    for item in full_items:
        seq = item["seq"]
        actor_alias = item.get("actor")
        if actor_alias and actor_alias not in first_seq_by_actor:
            first_seq_by_actor[actor_alias] = seq
        resp = item.get("resp", {})
        issued = resp.get("issues")
        if not issued or seq in configured_login_failed_seqs:
            continue
        if anchor_seq is not None and issued == anchor_actor and seq > anchor_seq:
            continue
        if resp.get("identity_source") == "config" or issued not in issued_seq_by_actor:
            issued_seq_by_actor[issued] = seq

    anchor_identity_idx = None
    for actor_alias in actor_aliases.values():
        login_seq = issued_seq_by_actor.get(actor_alias)
        if login_seq is None:
            first_seq = first_seq_by_actor[actor_alias]
            for prev_seq in range(first_seq - 1, 0, -1):
                if prev_seq in configured_login_failed_seqs:
                    continue
                prev_item = full_items[prev_seq - 1]
                issued_other = prev_item.get("resp", {}).get("issues")
                if (prev_item.get("basis") == "login" and 200 <= prev_item['status'] < 300
                        and (issued_other is None or issued_other == actor_alias)):
                    login_seq = prev_seq
                    break
        if login_seq is not None:
            login_fields = full_items[login_seq - 1].get("resp", {}).get("fields") or {}
            actors_summary[actor_alias] = {"login_seq": login_seq, "ids": dict(login_fields)}
            login_resp = full_items[login_seq - 1].get('resp', {})
            if login_resp.get('identity_source') == 'config' and login_resp.get('issues') == actor_alias:
                actors_summary[actor_alias].update(source='config', user=login_resp['identity_user'])
                if actor_alias == anchor_actor:
                    anchor_identity_idx = login_seq - 1

    phases = [m["phase"] for m in meta]
    phase_counts = dict(Counter(phases))
    flow, flow_truncated = _build_flow(phases)
    total = len(full_items)
    relations, relations_truncated = value_relations(events, pseudonyms.alias)

    def assemble(kept_indices: set[int]) -> dict:
        kept_list = [full_items[i] for i in sorted(kept_indices)]
        omitted = _build_omitted(total, kept_indices, meta)
        out = {
            "schema_version": SCHEMA,
            "start": start_str,
            "anchor_seq": anchor_seq,
            "counts": {"total": total, "kept": len(kept_list), "phases": phase_counts},
            "flow": flow,
        }
        if flow_truncated:
            out["flow_truncated"] = True
        out["actors"] = {key: info for key, info in actors_summary.items() if info['login_seq'] - 1 in kept_indices}
        out["events"] = kept_list
        out["omitted"] = omitted
        if parsed_ownership:
            out['ownership_revision'] = parsed_ownership.revision
        # Relations are supplemental observations, pruned before required session facts.
        retained = [link for link in relations if link['from']['seq'] - 1 in kept_indices
                    and link['to']['seq'] - 1 in kept_indices]
        if retained:
            out['relations'] = {'kind': 'observation', 'meaning': 'value_reuse_candidates', 'items': [],
                                'limits': {'links': 32, 'depth': 4, 'fields': 64, 'list_items': 10},
                                'truncated': relations_truncated or len(retained) < len(relations)}
            for link in retained:
                out['relations']['items'].append(link)
                if _byte_size(out) > max_bytes:
                    out['relations']['items'].pop()
                    out['relations']['truncated'] = True
                    break
            if not out['relations']['items']:
                del out['relations']
        return out

    # 3) 축약 규칙 (1): 필수 보존 집합(must)
    must: set[int] = {0, total - 1, *configured_login_idxs}
    for idx, m in enumerate(meta):
        if m["is_anchor"] or m["phase"] == "auth":
            must.add(idx)
        if idx > 0 and m["phase"] != meta[idx - 1]["phase"]:
            must.add(idx)
        if m["is_anchor"] and m["from_idx"] is not None:
            must.add(m["from_idx"])

    kept: set[int] = set(range(total))
    summary = assemble(kept)
    if _byte_size(summary) <= max_bytes:
        return summary

    # 축약 규칙 (2): 같은 패턴이 3건 이상 연속되면 처음·끝과 must만 남기고 가운데 생략
    run_start = 0
    while run_start < total:
        run_end = run_start + 1
        while run_end < total and meta[run_end]["run_key"] == meta[run_start]["run_key"]:
            run_end += 1
        if run_end - run_start >= 3:
            for idx in range(run_start + 1, run_end - 1):
                if idx not in must:
                    kept.discard(idx)
        run_start = run_end

    summary = assemble(kept)
    if _byte_size(summary) <= max_bytes:
        return summary

    # 축약 규칙 (3): must가 아닌 이벤트를 recon < other < object, anchor 거리 먼 순, seq 순으로 생략
    def anchor_dist(idx: int) -> int:
        if anchor_seq is None:
            return 0
        return abs((idx + 1) - anchor_seq)

    non_must = sorted(
        (idx for idx in kept if idx not in must),
        key=lambda idx: (PHASE_DROP_RANK[meta[idx]["phase"]], -anchor_dist(idx), idx),
    )

    if non_must:
        cur_bytes = _byte_size(summary)
        excess = cur_bytes - max_bytes
        if excess > 0:
            target_cut = max(0, excess - 512)
            est_cut = 0
            batch_pos = 0
            while batch_pos < len(non_must) and est_cut < target_cut:
                idx = non_must[batch_pos]
                est_cut += _byte_size(full_items[idx])
                kept.discard(idx)
                batch_pos += 1
            summary = assemble(kept)
            while _byte_size(summary) > max_bytes and batch_pos < len(non_must):
                kept.discard(non_must[batch_pos])
                batch_pos += 1
                summary = assemble(kept)
        if _byte_size(summary) <= max_bytes:
            return summary

    # 축약 규칙 (4): non-anchor 상세 제거 → anchor 일반 상세 제거(소유자 근거 보존) → non-anchor must 생략(auth 마지막)
    non_anchor_kept = sorted(
        (idx for idx in kept if not meta[idx]["is_anchor"]),
        key=lambda idx: (meta[idx]["phase"] == "auth", -anchor_dist(idx), idx),
    )
    for idx in non_anchor_kept:
        _strip_event_details(full_items[idx])
        summary = assemble(kept)
        if _byte_size(summary) <= max_bytes:
            return summary

    for idx in sorted(kept):
        if meta[idx]["is_anchor"]:
            _strip_event_details(full_items[idx])
    summary = assemble(kept)
    if _byte_size(summary) <= max_bytes:
        return summary

    # assemble은 연결한 기록이 빠지면 actors 항목도 지우므로 기준 요청의 근거는 끝까지 남긴다.
    for idx in non_anchor_kept:
        if idx == anchor_identity_idx:
            continue
        kept.discard(idx)
        summary = assemble(kept)
        if _byte_size(summary) <= max_bytes:
            return summary

    # 축약 규칙 (5): 한도를 도저히 맞출 수 없다
    raise ValueError("session summary budget too small")


def main(argv: list[str]) -> int:
    """python -m ap_eye.collector.session_summary <request_id> [--max-bytes N] [--ownership PATH]"""
    usage = "usage: python -m ap_eye.collector.session_summary <request_id> [--max-bytes N] [--ownership PATH]"
    args = list(argv)
    max_bytes = MAX_BYTES
    ownership_path: str | None = None
    if "--max-bytes" in args:
        pos = args.index("--max-bytes")
        if pos + 1 >= len(args):
            print(usage, file=sys.stderr)
            return 2
        try:
            max_bytes = int(args[pos + 1])
        except ValueError:
            print("invalid --max-bytes", file=sys.stderr)
            return 2
        del args[pos: pos + 2]
    if "--ownership" in args:
        pos = args.index("--ownership")
        if pos + 1 >= len(args):
            print(usage, file=sys.stderr)
            return 2
        ownership_path = args[pos + 1]
        del args[pos: pos + 2]
    if len(args) != 1 or args[0].startswith("-"):
        print(usage, file=sys.stderr)
        return 2
    ownership = load_ownership(ownership_path)
    summary = summarize_session(group_session(es_search(), args[0]), max_bytes=max_bytes,
                                ownership=ownership, include_masked=stage2_prefix_previews_enabled())
    raw = json.dumps(summary, ensure_ascii=False, indent=1)
    print(raw)
    print(f"summary_bytes={_byte_size(summary)} kept={summary['counts']['kept']}/{summary['counts']['total']}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
