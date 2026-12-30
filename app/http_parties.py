"""PR-61 HTTP surface: the four parties a notice needs (Delivery Plan §02).

The party map is a read; designating a notice recipient is a write gated on
``party_update``, and the service check is the question a notice is about to ask. None of
these routes can derive one party from another — ``POST /notice-recipient`` refuses
``same_as`` outright.

Routes:

* ``GET  /v1/projects/{project_id}/party-separation`` — the four parties and the overlaps.
* ``POST /v1/projects/{project_id}/notice-recipient`` — designate the addressee and its basis.
* ``GET  /v1/projects/{project_id}/notice-recipient/service-check`` — can a notice be
  served on this party, and if not, why.
"""
from __future__ import annotations

from . import parties, projects
from .auth import Actor
from .db import Store


class PartyHandlers:
    def __init__(self, store: Store):
        self.store = store

    def party_separation(self, actor: Actor, params, query, body):
        return 200, parties.separation(self.store, actor, params["project_id"])

    def designate_notice_recipient(self, actor: Actor, params, query, body):
        projects.get_project(self.store, actor, params["project_id"])
        return 200, parties.designate(
            self.store, actor, params["project_id"],
            organisation_id=body.get("organisation_id"),
            person_id=body.get("person_id"),
            legal_name_snapshot=body.get("legal_name_snapshot") or "",
            service_basis_ref=body.get("service_basis_ref"),
            source_ref=body.get("source_ref") or "",
            same_as=body.get("same_as"))

    def notice_service_check(self, actor: Actor, params, query, body):
        return 200, parties.service_check(
            self.store, actor, params["project_id"],
            recipient_org_id=query.get("recipient_org_id") or None,
            recipient_person_id=query.get("recipient_person_id") or None)
