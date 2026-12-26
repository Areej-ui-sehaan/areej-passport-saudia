"""Identifiers, time, canonical JSON and digest helpers.

Time rules (PRD 13, Types and time): instants must carry an UTC offset;
naive local times are rejected as ambiguous.  Date-only statements are
preserved as dates and never manufacture a midnight instant.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import re
import uuid
from datetime import datetime, timezone, date

from .errors import validation


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


def correlation_id() -> str:
    return "REQ-" + uuid.uuid4().hex[:8].upper()


def now_dt() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_instant(value, field: str) -> datetime:
    """Parse an ISO-8601 instant; require an explicit offset."""
    if not isinstance(value, str) or not value.strip():
        raise validation(f"{field} must be an ISO-8601 instant with UTC offset.",
                         missing_field=field)
    text = value.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise validation(f"{field} is not a valid ISO-8601 instant.",
                         missing_field=field)
    if dt.tzinfo is None:
        raise validation(
            f"{field} is ambiguous: an explicit UTC offset is required "
            "(record the original offset for local times).",
            missing_field=field)
    return dt.astimezone(timezone.utc)


def parse_date(value, field: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        raise validation(f"{field} must be a date (YYYY-MM-DD).", missing_field=field)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise validation(f"{field} is not a valid calendar date.", missing_field=field)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical_json(obj) -> bytes:
    """Deterministic JSON for digests (subset of RFC 8785 intent, PRD 15)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def token_hash(token: str) -> str:
    return sha256_hex(token.encode("utf-8"))


def new_token() -> str:
    return secrets.token_urlsafe(32)
