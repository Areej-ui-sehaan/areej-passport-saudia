"""PR-64 HTTP surface: a survey is an intention, and a prospect list is arithmetic (§03).

These routes are **organisation-scoped**, not project-scoped: sizing demand happens before
any project exists, on the seller's own study. A list or a claim belonging to another
organisation is concealed as `404 NOT_FOUND` rather than named.

Nine routes, and one of them refuses on purpose:

* ``GET  /v1/demand/claims`` — the intention register and what each claim does not support.
* ``POST /v1/demand/claims`` — record a published intention.
* ``GET  /v1/demand/claims/{claim_id}`` — one claim.
* ``POST /v1/demand/claims/{claim_id}/convert`` — **always refuses**: a survey cannot become
  flush counts, market share, spend or a probability, and the refusal says which.
* ``GET  /v1/demand/prospect-lists`` — the lists.
* ``POST /v1/demand/prospect-lists`` — create one, with the fee and what agreed it.
* ``GET  /v1/demand/prospect-lists/{list_id}`` — the list with its inputs, accounts and gaps.
* ``POST /v1/demand/prospect-lists/{list_id}/inputs`` — one sourced input.
* ``POST /v1/demand/prospect-lists/{list_id}/accounts`` — one account.
* ``GET  /v1/demand/prospect-lists/{list_id}/size`` — the ceiling and the downside, or the
  reason it will not compute.
"""
from __future__ import annotations

from . import demand
from .auth import Actor
from .db import Store


class DemandHandlers:
    def __init__(self, store: Store):
        self.store = store

    def demand_claims(self, actor: Actor, params, query, body):
        return 200, demand.list_claims(self.store, actor)

    def record_demand_claim(self, actor: Actor, params, query, body):
        return 201, demand.record_claim(
            self.store, actor,
            publisher=body.get("publisher"), title=body.get("title"),
            source_ref=body.get("source_ref"),
            published_on=body.get("published_on"),
            surveyed_base=body.get("surveyed_base"),
            statement=body.get("statement"),
            figure=body.get("figure") or "",
            geography=body.get("geography") or "",
            does_not_support=body.get("does_not_support") or [])

    def demand_claim(self, actor: Actor, params, query, body):
        return 200, demand.get_claim(self.store, actor, params["claim_id"])

    def convert_demand_claim(self, actor: Actor, params, query, body):
        claim = demand.get_claim(self.store, actor, params["claim_id"])
        # Raises on every conversion this register knows how to refuse — which is all of
        # them.  The route exists so the refusal is reachable over the wire, not buried.
        return 200, demand.convert_claim(claim, body.get("to"))

    def prospect_lists(self, actor: Actor, params, query, body):
        return 200, demand.list_lists(self.store, actor)

    def create_prospect_list(self, actor: Actor, params, query, body):
        return 201, demand.create_list(
            self.store, actor, label=body.get("label"), as_of=body.get("as_of"),
            fee_per_case=body.get("fee_per_case"),
            fee_basis_ref=body.get("fee_basis_ref"),
            currency=body.get("currency") or "INR")

    def prospect_list(self, actor: Actor, params, query, body):
        return 200, demand.get_list(self.store, actor, params["list_id"])

    def record_prospect_input(self, actor: Actor, params, query, body):
        return 201, demand.record_input(
            self.store, actor, params["list_id"], name=body.get("name"),
            value=body.get("value"), source_ref=body.get("source_ref"),
            obtained_on=body.get("obtained_on"),
            source_kind=body.get("source_kind") or "count",
            note=body.get("note") or "",
            replace=bool(body.get("replace")))

    def record_prospect_account(self, actor: Actor, params, query, body):
        return 201, demand.record_account(
            self.store, actor, params["list_id"],
            account_ref=body.get("account_ref"),
            relationship=body.get("relationship") or "DEVELOPER",
            source_ref=body.get("source_ref"),
            legal_name=body.get("legal_name") or "",
            parent_account_ref=body.get("parent_account_ref") or "")

    def prospect_list_size(self, actor: Actor, params, query, body):
        purchases = body.get("purchases") if body else None
        if purchases is None and query.get("purchases"):
            purchases = int(query["purchases"])
        return 200, demand.size_list(self.store, actor, params["list_id"],
                                     purchases=purchases)
