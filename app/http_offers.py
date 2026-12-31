"""PR-67 HTTP surface: the offer cannot outrun the record it stands on (§03).

Organisation-scoped. Another organisation's offer is concealed as `404`.

Seven routes:

* ``GET  /v1/demand/offers`` — the offers, each as the register stands today.
* ``POST /v1/demand/offers`` — open one, naming the register and declaring the basis.
* ``GET  /v1/demand/offers/{offer_id}`` — parties, their positions, and what the record
  supports.
* ``POST /v1/demand/offers/{offer_id}/parties`` — put a person on the offer (refused if the
  register has since excluded them or their arrangement is closed).
* ``POST /v1/demand/offers/{offer_id}/parties/{interviewee_ref}/withdraw`` — take one off, with
  the reason.
* ``POST /v1/demand/offers/{offer_id}/basis`` — declare a narrower basis; never a wider one.
* ``POST /v1/demand/offers/{offer_id}/withdraw`` — withdraw it, keeping the row and the reason.
"""
from __future__ import annotations

from . import offers
from .auth import Actor
from .db import Store


class OfferHandlers:
    def __init__(self, store: Store):
        self.store = store

    def offers(self, actor: Actor, params, query, body):
        return 200, offers.list_offers(self.store, actor)

    def open_offer(self, actor: Actor, params, query, body):
        return 201, offers.open_offer(
            self.store, actor, register_id=body.get("register_id"),
            offer_ref=body.get("offer_ref"), label=body.get("label"),
            scope=body.get("scope"), basis=body.get("basis") or "TWO_PARTY_RECORD",
            basis_ref=body.get("basis_ref"))

    def offer(self, actor: Actor, params, query, body):
        return 200, offers.offer_report(self.store, actor, params["offer_id"])

    def add_offer_party(self, actor: Actor, params, query, body):
        return 201, offers.add_party(
            self.store, actor, params["offer_id"],
            interviewee_ref=body.get("interviewee_ref"),
            role_in_offer=body.get("role_in_offer") or "BUYER",
            evidence_ref=body.get("evidence_ref"))

    def withdraw_offer_party(self, actor: Actor, params, query, body):
        return 200, offers.withdraw_party(
            self.store, actor, params["offer_id"], params["interviewee_ref"],
            basis_ref=body.get("basis_ref"))

    def amend_offer_basis(self, actor: Actor, params, query, body):
        return 200, offers.amend_basis(
            self.store, actor, params["offer_id"], basis=body.get("basis"),
            basis_ref=body.get("basis_ref"))

    def withdraw_offer(self, actor: Actor, params, query, body):
        return 200, offers.withdraw_offer(
            self.store, actor, params["offer_id"], basis_ref=body.get("basis_ref"))
