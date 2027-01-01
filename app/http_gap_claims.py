"""PR-72 HTTP surface: the gap claim that points at a replay (§04).

A claim is the one record in the product that can say a capability gap is supported, and every
route is built so it can only say less than a seller would like: it points at a replay, it asserts
feature absence on one case, and it must acknowledge the three things it leaves open. There is no
endpoint that writes a finding, a share, a forecast or a price, and no endpoint that edits a claim
— a withdrawal is a later row with a reason.

Routes:

* ``POST /v1/alternatives/{alternative_id}/gap-claims`` — record a claim against that alternative,
  naming the replay it stands on and the three items it leaves unresolved.
* ``GET  /v1/alternatives/{alternative_id}/gap-claims`` — the claims against one alternative.
* ``GET  /v1/gap-claims/{claim_id}`` — one claim: its replay, the demonstrations that failed, the
  four items with the state of each, and what it does not establish.
* ``GET  /v1/gap-claims/{claim_id}/report`` — the same, named for what a reader is asking for.
* ``POST /v1/gap-claims/{claim_id}/withdraw`` — take it back, with the reason.
"""
from __future__ import annotations

from . import gap_claims
from .auth import Actor
from .db import Store


class GapClaimHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_gap_claim(self, actor: Actor, params, query, body):
        return 201, gap_claims.record_claim(
            self.store, actor, params["alternative_id"],
            claim_ref=body.get("claim_ref"), replay=body.get("replay"),
            acknowledges=body.get("acknowledges"), asserted_on=body.get("asserted_on"),
            note=body.get("note") or "", extra=body)

    def list_gap_claims(self, actor: Actor, params, query, body):
        return 200, gap_claims.list_claims(self.store, actor, params["alternative_id"])

    def get_gap_claim(self, actor: Actor, params, query, body):
        return 200, gap_claims.get_claim(self.store, actor, params["claim_id"])

    def gap_claim_report(self, actor: Actor, params, query, body):
        return 200, gap_claims.report(self.store, actor, params["claim_id"])

    def withdraw_gap_claim(self, actor: Actor, params, query, body):
        return 200, gap_claims.withdraw_claim(
            self.store, actor, params["claim_id"],
            reason=body.get("reason") or body.get("withdrawal_reason"), extra=body)
