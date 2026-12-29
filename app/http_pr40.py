"""PR-40 HTTP surface: the receipt a phone renders, and participation counts.

``GET /v1/field/receipts/{batch_id}`` is the whole field screen as data: the
localised strings, the one permission indicator that may appear, the duty
contact that survives a disconnection, and the official channels. Passing
``online=false`` is how the page asks for the offline rendering — the answer
never carries a permission indicator.
"""
from __future__ import annotations

from . import field
from .auth import Actor
from .db import Store


def _flag(value, default=True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() not in {"0", "false", "no", "off"}


class Pr40Handlers:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------------ receipt --
    def field_locales(self, actor: Actor, params, query, body):
        return 200, {"locales": [{"locale": key, "label": value}
                                 for key, value in field.LOCALES.items()],
                     "default": field.DEFAULT_LOCALE,
                     "strings": len(field.STRINGS)}

    def field_receipt(self, actor: Actor, params, query, body):
        return 200, field.receipt(
            self.store, actor, params["batch_id"],
            locale=query.get("locale") or field.DEFAULT_LOCALE,
            online=_flag(query.get("online")),
            revision_id=query.get("revision_id") or None,
            # A date lets a reader (and a test) ask the same question twice and
            # get the same answer, instead of "whoever was staffed at 09:00".
            at=query.get("at") or None)

    def field_catalogue(self, actor: Actor, params, query, body):
        """Whether every locale can render the whole screen — no fallbacks."""
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, field.catalogue_report()

    # ----------------------------------------------------------- channels --
    def list_field_channels(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"items": field.official_channels(
            self.store, purpose=query.get("purpose") or None),
            "purposes": list(field.PURPOSES)}

    def declare_field_channel(self, actor: Actor, params, query, body):
        return 201, field.declare_channel(
            self.store, actor, purpose=body.get("purpose") or "",
            channel=body.get("channel") or "",
            reference=body.get("reference") or "",
            issued_by_org=body.get("issued_by_org"),
            labels=body.get("labels"),
            checked_at=body.get("checked_at"))

    # ------------------------------------------------------ participation --
    def project_participation(self, actor: Actor, params, query, body):
        return 200, field.participation(self.store, actor,
                                        params["project_id"])

    def project_participation_performance(self, actor: Actor, params, query,
                                          body):
        """Performance **by participation mode** (A21), not a bare count."""
        report = field.participation(self.store, actor, params["project_id"])
        return 200, {"project_id": params["project_id"],
                     "performance": report["performance"],
                     "counts": report["counts"],
                     "mode_rules": report["rules"],
                     "uploads_do_not_count": True,
                     "excluded_artefacts": report["excluded_artefacts"],
                     "generated_at": report["generated_at"]}

    # ------------------------------------------------------ offline bundle --
    def issue_field_bundle(self, actor: Actor, params, query, body):
        return 201, field.issue_offline_bundle(
            self.store, actor,
            batch_ids=body.get("batch_ids") or [],
            locales=body.get("locales") or [field.DEFAULT_LOCALE],
            at=body.get("at") or None,
            expires_in_minutes=body.get("expires_in_minutes"))

    def verify_field_bundle(self, actor: Actor, params, query, body):
        return 200, field.verify_offline_bundle(
            self.store, actor, bundle_id=params["bundle_id"],
            digest=(body or {}).get("digest") if isinstance(body, dict) else None)
