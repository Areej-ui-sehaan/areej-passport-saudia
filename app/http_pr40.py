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
            revision_id=query.get("revision_id") or None)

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
            issued_by_org=body.get("issued_by_org"))

    # ------------------------------------------------------ participation --
    def project_participation(self, actor: Actor, params, query, body):
        return 200, field.participation(self.store, actor,
                                        params["project_id"])
