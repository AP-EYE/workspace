"""Known-attack-vocabulary signature matching on path+query, status-independent.

Rationale: #168 review showed status-code rules (API2/API9-style) miss attacks
that succeed with 2xx. This looks at the request target shape instead, the
same way `path_dotdot_segment`/`path_traversal_attempt` already do for one
narrow case, extended to a wider (but still research-only) vocabulary.

Caveat: this matches literal payload tokens used by *these* generators
(ATRDF/FUR). It is not a general WAF signature set and real attackers can
evade known-token matching; it needs independent data before any production
claim, exactly like `path_dotdot_segment`.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

_PATTERNS = (
    re.compile(r"\.\.(%2f|%5c|/|\\)", re.I),
    re.compile(r"<script", re.I),
    re.compile(r"\bunion\b.{0,20}\bselect\b", re.I),
    re.compile(r"\bor\b\s*['\"]?\d+\s*=\s*\d+", re.I),
    re.compile(r"\bor\b\s*['\"][a-z0-9]['\"]?\s*=\s*['\"]?[a-z0-9]['\"]?", re.I),
    re.compile(r"etc[/%]+passwd", re.I),
    re.compile(r"javascript:", re.I),
    re.compile(r"\$\{.*jndi", re.I),
)


def _decoded(value: str, max_decodes: int = 4) -> str:
    for _ in range(max_decodes):
        decoded = unquote(value)
        if decoded == value:
            break
        value = decoded
    return value


def url_signature_match(url: str) -> bool:
    """True if the request target (path+query only) contains a known attack token.

    Never returns or logs the matched text; callers must not persist `url`.
    """
    split = urlsplit(url)
    target = _decoded(split.path + "?" + split.query)
    return any(pattern.search(target) for pattern in _PATTERNS)
