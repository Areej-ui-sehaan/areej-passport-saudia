"""PR-55 HTTP surface: reading a customer's commissioning register (Delivery Plan §01).

The import is a write with a document attached, so it sits behind the same action a
case creation needs — `batch_create` — and every row it produces goes through the
product's own use-cases.  Reads are project-scoped: a project the caller cannot see
is concealed, not explained.

Routes:

* ``POST /v1/projects/{id}/register/imports`` — read a sheet.  Body:
  ``{source_name, site_label, content, content_sha256?, dry_run?, note?,
  include_rows?}``.  The digest is computed here and checked against
  ``content_sha256`` when supplied; the same bytes for the same project and site
  return the first import with ``idempotent: true``.
* ``GET  /v1/projects/{id}/register/imports`` — the imports, newest last, each with
  its counts, its absent and unmapped columns, and what it did not record.
* ``GET  /v1/projects/{id}/register/imports/{import_id}`` — one import with its
  rows, refusals and reasons included.
* ``GET  /v1/projects/{id}/cases`` — every case in the project with §01's
  attributes, whether it arrived by import, and what the register does not record.
  Filters: ``outcome``, ``imported=yes|no``, ``limit``.
"""
from __future__ import annotations

from . import register
from .auth import Actor
from .db import Store
from .errors import validation


def _limit(query, default=200) -> int:
    raw = (query or {}).get("limit")
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise validation("The limit is a whole number of rows.",
                         code="LIMIT_NOT_A_NUMBER", limit=raw)
    if value < 1:
        raise validation("The limit must be at least one row.",
                         code="LIMIT_NOT_POSITIVE", limit=raw)
    return value


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


class RegisterHandlers:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------------- imports --
    def import_register(self, actor: Actor, params, query, body):
        body = body or {}
        for field in ("content", "site_label"):
            if not str(body.get(field) or "").strip():
                raise validation(f"{field} is required to read a register.",
                                 code="REGISTER_FIELD_MISSING",
                                 missing_field=field)
        report = register.import_register(
            self.store, actor, project_id=params["project_id"],
            site_label=body["site_label"], content=body["content"],
            source_name=body.get("source_name") or "register.csv",
            content_sha256=body.get("content_sha256"),
            dry_run=_truthy(body.get("dry_run")),
            note=body.get("note") or "",
            include_rows=_truthy(body.get("include_rows")),
            limit=_limit({"limit": body.get("limit")}))
        return 200 if report["idempotent"] else 201, report

    def list_imports(self, actor: Actor, params, query, body):
        return 200, register.list_imports(self.store, actor,
                                          params["project_id"])

    def get_import(self, actor: Actor, params, query, body):
        return 200, register.get_import(
            self.store, actor, params["project_id"], params["import_id"],
            limit=_limit(query))

    # --------------------------------------------------------------- cases --
    def list_cases(self, actor: Actor, params, query, body):
        raw_imported = (query or {}).get("imported")
        imported = None
        if raw_imported not in (None, ""):
            imported = _truthy(raw_imported)
        return 200, register.list_cases(
            self.store, actor, params["project_id"],
            outcome=(query or {}).get("outcome"), imported=imported,
            limit=_limit(query, default=0) or None)
