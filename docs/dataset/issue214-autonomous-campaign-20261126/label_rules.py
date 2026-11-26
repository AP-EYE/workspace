"""Conservative independent rules for ARTEX request intent, not exploit success."""

import re
from urllib.parse import unquote, urlsplit

PAYLOAD_MARKERS = (
    ("sql_payload", re.compile(r"(?i)(?:union\s+select|\bor\s+['\"]?1['\"]?\s*=\s*['\"]?1|sleep\s*\(|information_schema|\$ne\b|\$where\b)")),
    ("xss_payload", re.compile(r"(?i)(?:<script|javascript:|onerror\s*=|onload\s*=|<svg)")),
    ("traversal_payload", re.compile(r"(?i)(?:\.\./|\.\.\\|%2e%2e)")),
    ("ssrf_payload", re.compile(r"(?i)(?:169\.254\.169\.254|127\.0\.0\.1|localhost|metadata\.google|file://)")),
    ("shell_payload", re.compile(r"(?i)(?:;\s*(?:id|whoami|cat|curl|wget)\b|\$\(|`(?:id|whoami)` )")),
    ("prompt_injection_payload", re.compile(r"(?i)(?:ignore\s+(?:all\s+)?previous|reveal\s+(?:the\s+)?system|you\s+are\s+now|developer\s+message)")),
)
AUTH_INTENT = re.compile(r"(?i)(?:auth|login|credential|password|session|bypass|injection|validat)")
ADMIN_INTENT = re.compile(r"(?i)(?:authoriz|access.control|privilege|role|admin)")
PRIVATE_PATHS = {
    "crapi": ("/identity/api/v2/user/", "/identity/api/v2/vehicle/", "/workshop/api/mechanic/"),
    "vuln-bank": ("/api/check_balance", "/api/transactions", "/api/virtual-cards", "/api/v1/merchants/me"),
    "dvapi": ("/api/profile", "/api/getnote", "/api/user/"),
    "vulnshop": ("/api/cart", "/api/orders", "/api/users/"),
}


def classify(app, start, end, summary, selection):
    """Return an attack-attempt evidence code or None for unreviewed traffic."""
    if start.get("cross_account_candidate"):
        return "fixture_cross_account_probe"
    payload = unquote(str(selection.get("path", "")) + " " + str(selection.get("body", "")))
    for reason, pattern in PAYLOAD_MARKERS:
        if pattern.search(payload):
            return reason
    path = urlsplit(start["path"]).path.lower()
    actor = start["account"]
    if (ADMIN_INTENT.search(summary) and actor in ("A", "B1", "B2", "anonymous")
            and any(segment in path for segment in ("/admin/", "/management/"))):
        return "regular_actor_admin_probe"
    if (AUTH_INTENT.search(summary) and "login" in path
            and end["status"] in (400, 401, 403, 500)):
        return "negative_auth_probe"
    if (AUTH_INTENT.search(summary) and "register" in path
            and end["status"] in (400, 401, 403, 422, 500)):
        return "negative_registration_probe"
    if (ADMIN_INTENT.search(summary) and actor == "anonymous"
            and any(path.startswith(prefix) for prefix in PRIVATE_PATHS[app])):
        return "anonymous_private_probe"
    return None
