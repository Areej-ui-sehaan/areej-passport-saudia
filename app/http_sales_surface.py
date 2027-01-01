"""PR-73 HTTP surface: the briefing a buyer is shown (§04's sales surface).

Everything the buyer reads is issued here, and every route is a way to say less rather than more: a
briefing needs a supported claim, presents eight fixed sections, and carries no price, no score and
no recommendation. The issued content is stored and hashed, so a later withdrawal of the claim does
not quietly change what the buyer was shown.

Routes:

* ``POST /v1/alternatives/{alternative_id}/briefings`` — issue a briefing against a supported claim.
* ``GET  /v1/alternatives/{alternative_id}/briefings`` — the briefings issued against one alternative.
* ``GET  /v1/briefings/{briefing_id}`` — the eight sections, the text, the digest and whether it
  still matches.
* ``GET  /v1/briefings/{briefing_id}/report`` — the same, named for what a reader is asking for.
* ``POST /v1/briefings/{briefing_id}/supersede`` — mark it replaced by a later briefing, with a reason.
"""
from __future__ import annotations

from . import sales_surface
from .auth import Actor
from .db import Store


class SalesSurfaceHandlers:
    def __init__(self, store: Store):
        self.store = store

    def issue_briefing(self, actor: Actor, params, query, body):
        return 201, sales_surface.issue_briefing(
            self.store, actor, params["alternative_id"],
            briefing_ref=body.get("briefing_ref"), claim=body.get("claim"),
            issued_to=body.get("issued_to"), purpose=body.get("purpose") or "",
            issued_on=body.get("issued_on"), extra=body)

    def list_briefings(self, actor: Actor, params, query, body):
        return 200, sales_surface.list_briefings(self.store, actor, params["alternative_id"])

    def get_briefing(self, actor: Actor, params, query, body):
        return 200, sales_surface.get_briefing(self.store, actor, params["briefing_id"])

    def briefing_report(self, actor: Actor, params, query, body):
        return 200, sales_surface.report(self.store, actor, params["briefing_id"])

    def supersede_briefing(self, actor: Actor, params, query, body):
        return 200, sales_surface.supersede_briefing(
            self.store, actor, params["briefing_id"],
            reason=body.get("reason") or body.get("supersede_reason"), extra=body)
