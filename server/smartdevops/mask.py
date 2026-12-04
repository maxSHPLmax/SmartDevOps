"""Masking of secret-looking values before they reach the store, the page or a log.

Every collector passes what it read through `mask_obj` (structured data) or `mask_text`
(free text such as log lines). The rules are deliberately broad: a masked harmless value
costs nothing, an unmasked secret is a breach of a hard rule.
"""
from __future__ import annotations

import re
from typing import Any

MASK = "***"

# Key names that look secret. Matched anywhere in the key, case-insensitive.
SECRET_KEY = re.compile(r"(TOKEN|KEY|SECRET|PASS|PWD|AUTH|COOKIE|CREDENTIAL|DSN)", re.IGNORECASE)
# user:password@ inside a URL.
URL_CREDS = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s/:@]+):([^\s/@]+)@")
# user@ inside a URL (no password); masked when the key says it is a URL (_URL keys).
URL_USER = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)([^\s/:@]+)@")
# KEY=value and KEY: value in free text.
KV = re.compile(r"(?P<key>\b[A-Za-z_][A-Za-z0-9_.\-]*)(?P<sep>\s*[=:]\s*)(?P<q>[\"']?)(?P<val>[^\s\"',;]+)(?P=q)")
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/\-]+=*")


def is_secret_key(key: str) -> bool:
    return bool(SECRET_KEY.search(key or ""))


def mask_url(value: str) -> str:
    return URL_CREDS.sub(lambda m: "%s%s:%s@" % (m.group(1), m.group(2), MASK), value)


def mask_value(key: str, value: Any) -> Any:
    if value is None or value == "":
        return value
    if is_secret_key(key):
        return MASK
    if isinstance(value, str):
        if key.upper().endswith("_URL") and URL_USER.search(value):
            return URL_USER.sub(lambda m: "%s%s@" % (m.group(1), MASK), mask_url(value))
        return mask_text(value)
    return value


def mask_text(text: str) -> str:
    if not text:
        return text
    out = mask_url(text)
    out = BEARER.sub(lambda m: "%s %s" % (m.group(1), MASK), out)

    def kv(m: re.Match) -> str:
        if not is_secret_key(m.group("key")) or m.group("val") == MASK:
            return m.group(0)
        q = m.group("q")
        return "%s%s%s%s%s" % (m.group("key"), m.group("sep"), q, MASK, q)

    return KV.sub(kv, out)


# S6 (D65): extra patterns for free log text.
JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}\b")
HEX_RUN = re.compile(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{32,}(?![0-9A-Za-z])")
B64_RUN = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{32,}={0,2}")


def _b64(m: re.Match) -> str:
    s = m.group(0)
    # Only a run that mixes digits with upper and lower case looks like a key; long paths and words stay.
    if any(c.isdigit() for c in s) and any(c.isupper() for c in s) and any(c.islower() for c in s):
        return MASK
    return s


def mask_log(text: str) -> str:
    """mask_text plus JWT-like strings, e-mail addresses, and hex or base64 runs of 32 characters or more."""
    if not text:
        return text
    out = JWT.sub(MASK, text)
    out = mask_text(out)
    out = EMAIL.sub(MASK, out)
    out = HEX_RUN.sub(MASK, out)
    return B64_RUN.sub(_b64, out)


def mask_obj(obj: Any, key: str = "") -> Any:
    """Mask a JSON-like structure: dict keys decide for their values; strings are scanned."""
    if isinstance(obj, dict):
        return {k: mask_obj(v, str(k)) if isinstance(v, (dict, list)) else mask_value(str(k), v)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask_obj(v, key) for v in obj]
    if isinstance(obj, str):
        return mask_value(key, obj) if key else mask_text(obj)
    return obj


def find_unmasked(text: str) -> list[str]:
    """Secret-looking values that are not masked. Used by the fixture scan test."""
    hits = []
    for m in KV.finditer(text):
        if is_secret_key(m.group("key")) and m.group("val") not in (MASK, "") and not _placeholder(m.group("val")):
            hits.append("%s=%s" % (m.group("key"), m.group("val")[:4] + "…"))
    for m in URL_CREDS.finditer(text):
        if m.group(3) != MASK and not _placeholder(m.group(3)):
            hits.append("url credentials for %s" % m.group(2))
    for m in BEARER.finditer(text):
        if not m.group(0).endswith(MASK):
            hits.append("%s token" % m.group(1))
    return hits


def _placeholder(value: str) -> bool:
    """Values that are obviously not secrets (examples, booleans, numbers, placeholders)."""
    v = value.strip().lower()
    return (
        v in ("true", "false", "yes", "no", "none", "null", "0", "1", "-", "changeme")
        or v.startswith(("replace_with", "<", "${", "example"))
        or v.isdigit()
    )
