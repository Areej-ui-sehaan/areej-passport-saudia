"""PR-69 HTTP surface: alternatives as citations with a demonstration to request (§04).

Recording an alternative is a commercial study of the market the buyer already lives in, so it
is gated on ``alternative_register`` — the same owning-organisation act as the §03 study
registry (``demand_study``, ``interview_record``, ``offer_record``). An alternative belongs to
the organisation, not to a project: the same portal or shared drive is compared against every
case, and §04's point is that the *demonstration* is what gets tied to one redacted case.

Every route can only *lower* what the record claims. There is no endpoint that records a
feature gap, a category uniqueness claim, an exclusive dataset, a willingness to pay, a score
or a result: a demonstration that has run is a replay against a case, and that is a different
record. Responses carry ``gap_established: false`` and the four unresolved items by name.

Routes:

* ``POST /v1/alternatives`` — record a tool a buyer may already use, with its citation,
  what it does not establish, and the demonstration to request.
* ``GET  /v1/alternatives`` — the organisation's register, optionally by kind or state.
* ``GET  /v1/alternatives/summary`` — what was asked, what never was, and what stays
  unresolved (registered before the ``{alternative_id}`` route so it is not shadowed).
* ``GET  /v1/alternatives/{alternative_id}`` — one alternative with its asks.
* ``POST /v1/alternatives/{alternative_id}/demonstrations`` — ask for one of §04's nine tasks.
* ``POST /v1/alternatives/{alternative_id}/demonstrations/{ask_id}/response`` — record that
  the demonstration was offered or refused, and why.
"""
from __future__ import annotations

from . import alternatives
from .auth import Actor
from .db import Store


class AlternativeHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_alternative(self, actor: Actor, params, query, body):
        return 201, alternatives.record_alternative(
            self.store, actor,
            alternative_ref=body.get("alternative_ref") or body.get("ref"),
            label=body.get("label"), kind=body.get("kind"),
            publisher=body.get("publisher"), title=body.get("title"),
            item_ref=body.get("item_ref") or "",
            source_ref=body.get("source_ref") or "",
            page_ref=body.get("page_ref") or "",
            retrieved_at=body.get("retrieved_at"),
            establishes=body.get("establishes"),
            does_not_establish=body.get("does_not_establish"),
            demonstration=body.get("demonstration"),
            note=body.get("note") or "",
            extra=body)

    def list_alternatives(self, actor: Actor, params, query, body):
        return 200, alternatives.list_alternatives(
            self.store, actor,
            kind=query.get("kind") or None, state=query.get("state") or None)

    def alternatives_summary(self, actor: Actor, params, query, body):
        return 200, alternatives.summary(self.store, actor)

    def get_alternative(self, actor: Actor, params, query, body):
        return 200, alternatives.get_alternative(self.store, actor,
                                                 params["alternative_id"])

    def ask_for_demonstration(self, actor: Actor, params, query, body):
        return 201, alternatives.ask_for_demonstration(
            self.store, actor, params["alternative_id"],
            task=body.get("task"), asked_of=body.get("asked_of") or "",
            asked_at=body.get("asked_at"), extra=body)

    def record_demonstration_response(self, actor: Actor, params, query, body):
        return 200, alternatives.record_response(
            self.store, actor, params["alternative_id"], params["ask_id"],
            response=body.get("response"), basis_ref=body.get("basis_ref") or "",
            extra=body)
