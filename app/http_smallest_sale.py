"""PR-66 HTTP surface: the smallest sale, rebuilt from the client's redacted copies (§03).

Organisation-scoped, like the rest of §03's commercial work. Another organisation's phase is
concealed as `404`.

Eleven routes:

* ``GET  /v1/smallest-sales`` — the phases.
* ``POST /v1/smallest-sales`` — open one: scope, client, the offer's dates, the opening
  quantity.
* ``GET  /v1/smallest-sales/{phase_id}`` — the whole report: criteria, deliverables, the
  rebuilt trail and any outside review.
* ``POST /v1/smallest-sales/{phase_id}/criteria`` — a success criterion, agreed in advance.
* ``POST /v1/smallest-sales/{phase_id}/criteria/{criterion_ref}/outcome`` — what happened
  against it, with the evidence.
* ``POST /v1/smallest-sales/{phase_id}/deliverables`` — one of four.
* ``POST /v1/smallest-sales/{phase_id}/copies`` — one of the client's redacted copies.
* ``GET  /v1/smallest-sales/{phase_id}/trail`` — the reconstruction on its own.
* ``POST /v1/smallest-sales/{phase_id}/conflict-closures`` — close a disagreement with a later
  copy of the same document.
* ``POST /v1/smallest-sales/{phase_id}/reviews`` — an outside reviewer's unaided reading.
* ``GET  /v1/smallest-sales/{phase_id}/reviews`` — the review on the record.
"""
from __future__ import annotations

from . import smallest_sale
from .auth import Actor
from .db import Store


class SmallestSaleHandlers:
    def __init__(self, store: Store):
        self.store = store

    def smallest_sales(self, actor: Actor, params, query, body):
        return 200, smallest_sale.list_phases(self.store, actor)

    def open_smallest_sale(self, actor: Actor, params, query, body):
        return 201, smallest_sale.open_phase(
            self.store, actor, label=body.get("label"), scope=body.get("scope"),
            client_ref=body.get("client_ref"), agreed_on=body.get("agreed_on"),
            started_on=body.get("started_on"),
            opening_quantity_raw=body.get("opening_quantity_raw", 0),
            unit=body.get("unit") or "litres",
            stated_closing_quantity_raw=body.get("stated_closing_quantity_raw"))

    def smallest_sale(self, actor: Actor, params, query, body):
        return 200, smallest_sale.rebuild_trail(self.store, actor, params["phase_id"])

    def record_sale_criterion(self, actor: Actor, params, query, body):
        return 201, smallest_sale.record_criterion(
            self.store, actor, params["phase_id"],
            criterion_ref=body.get("criterion_ref"), statement=body.get("statement"),
            satisfied_when=body.get("satisfied_when"), agreed_on=body.get("agreed_on"),
            agreed_with=body.get("agreed_with"), basis_ref=body.get("basis_ref"))

    def record_criterion_outcome(self, actor: Actor, params, query, body):
        return 200, smallest_sale.record_criterion_outcome(
            self.store, actor, params["phase_id"], params["criterion_ref"],
            met=bool(body.get("met")), evidence_ref=body.get("evidence_ref"),
            on=body.get("on"))

    def record_sale_deliverable(self, actor: Actor, params, query, body):
        return 201, smallest_sale.record_deliverable(
            self.store, actor, params["phase_id"],
            deliverable_ref=body.get("deliverable_ref"), kind=body.get("kind"),
            what=body.get("what"), due_on=body.get("due_on") or "",
            delivered_on=body.get("delivered_on") or "",
            source_ref=body.get("source_ref") or "")

    def record_client_copy(self, actor: Actor, params, query, body):
        return 201, smallest_sale.record_copy(
            self.store, actor, params["phase_id"], copy_ref=body.get("copy_ref"),
            document_ref=body.get("document_ref"), doc_kind=body.get("doc_kind"),
            revision_label=body.get("revision_label"),
            document_date=body.get("document_date"), source_ref=body.get("source_ref"),
            issued_by=body.get("issued_by") or "", received_by=body.get("received_by") or "",
            direction=body.get("direction") or "NONE",
            quantity_raw=body.get("quantity_raw"), redacted=bool(body.get("redacted")),
            redactions=body.get("redactions") or [],
            legible=body.get("legible", True))

    def smallest_sale_trail(self, actor: Actor, params, query, body):
        report = smallest_sale.rebuild_trail(self.store, actor, params["phase_id"])
        return 200, {"phase_id": report["phase"]["id"], "state": report["state"],
                     "trail": report["trail"], "rule": report["rule"]}

    def close_copy_conflict(self, actor: Actor, params, query, body):
        return 200, smallest_sale.close_conflict(
            self.store, actor, params["phase_id"], body.get("conflict_key"),
            later_copy_ref=body.get("later_copy_ref"), basis_ref=body.get("basis_ref"))

    def record_outside_review(self, actor: Actor, params, query, body):
        return 201, smallest_sale.record_review(
            self.store, actor, params["phase_id"], reviewer_ref=body.get("reviewer_ref"),
            reviewer_org_ref=body.get("reviewer_org_ref") or "",
            from_the_selling_organisation=bool(body.get("from_the_selling_organisation")),
            unaided=bool(body.get("unaided")), revision_said=body.get("revision_said"),
            receiving_party_said=body.get("receiving_party_said"),
            quantity_said=body.get("quantity_said"), basis_ref=body.get("basis_ref"),
            reviewed_on=body.get("reviewed_on"))

    def smallest_sale_reviews(self, actor: Actor, params, query, body):
        report = smallest_sale.rebuild_trail(self.store, actor, params["phase_id"])
        return 200, {"phase_id": report["phase"]["id"], "state": report["state"],
                     "review": report["review"],
                     "independently_readable": report["independently_readable"],
                     "rule": report["rule"]}
