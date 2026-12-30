"""PR-59 HTTP surface: published records as discovery leads (Delivery Plan §02).

Recording a lead is a citation, so it needs a session, a project the caller can see and
the action that lets them record external documents (``evidence_record``). Promotions and
contradiction closures assert that an operative document now exists, so they gate on
``instrument_record``. Every route here can only *lower* what the record claims, never
raise it: a lead is ``satisfies: false`` on every response and there is no endpoint that
sets a level of proof.

Routes:

* ``POST /v1/projects/{project_id}/leads`` — record a published document as a lead.
* ``GET  /v1/projects/{project_id}/leads`` — the project's leads, optionally by status.
* ``GET  /v1/leads/{lead_id}`` — one lead, with what it satisfies (nothing).
* ``POST /v1/leads/{lead_id}/promote`` — supply the operative document and match it.
* ``GET  /v1/leads/{lead_id}/valid-on?on=YYYY-MM-DD`` — was it in force on that date?
* ``POST /v1/projects/{project_id}/lead-contradictions`` — flag a disagreement.
* ``GET  /v1/projects/{project_id}/lead-contradictions`` — list them, both sides kept.
* ``POST /v1/lead-contradictions/{id}/resolve`` — name the later document.
* ``GET  /v1/projects/{project_id}/leads/summary`` — what is a lead, what is supplied.
"""
from __future__ import annotations

from . import leads, projects
from .auth import Actor
from .db import Store


class LeadHandlers:
    def __init__(self, store: Store):
        self.store = store

    def record_lead(self, actor: Actor, params, query, body):
        projects.get_project(self.store, actor, params["project_id"])
        return 201, leads.record_lead(
            self.store, actor, project_id=params["project_id"],
            publisher=body.get("publisher"), title=body.get("title"),
            retrieved_from=body.get("retrieved_from"),
            retrieved_at=body.get("retrieved_at"),
            establishes=body.get("establishes"),
            does_not_establish=body.get("does_not_establish"),
            item_ref=body.get("item_ref") or "",
            document_ref=body.get("document_ref") or "",
            page_ref=body.get("page_ref") or "",
            parcel_ref=body.get("parcel_ref") or "",
            phase=body.get("phase") or "",
            building_ref=body.get("building_ref") or "",
            process_ref=body.get("process_ref") or "",
            point_ref=body.get("point_ref") or "",
            stream_category=body.get("stream_category") or "",
            project_stage=body.get("project_stage") or "UNSTATED",
            published_valid_from=body.get("published_valid_from"),
            published_valid_to=body.get("published_valid_to"),
            extra=body)

    def list_leads(self, actor: Actor, params, query, body):
        return 200, leads.list_leads(
            self.store, actor, params["project_id"],
            status=query.get("status") or None,
            stage=query.get("project_stage") or None)

    def lead_summary(self, actor: Actor, params, query, body):
        return 200, leads.summary(self.store, actor, params["project_id"])

    def get_lead(self, actor: Actor, params, query, body):
        return 200, leads.get_lead(self.store, actor, params["lead_id"])

    def promote_lead(self, actor: Actor, params, query, body):
        return 200, leads.promote_lead(
            self.store, actor, params["lead_id"],
            instrument_id=body.get("instrument_id"),
            evidence_id=body.get("evidence_id"),
            activity_date=body.get("activity_date"))

    def lead_valid_on(self, actor: Actor, params, query, body):
        return 200, leads.lead_valid_on(
            self.store, actor, params["lead_id"], on_date=query.get("on") or None)

    def record_contradiction(self, actor: Actor, params, query, body):
        projects.get_project(self.store, actor, params["project_id"])
        out = leads.record_contradiction(
            self.store, actor, project_id=params["project_id"],
            subject=body.get("subject"), lead_id=body.get("lead_id"),
            other_ref=body.get("other_ref"), detail=body.get("detail"))
        return (200 if out.get("duplicate") else 201), out

    def list_contradictions(self, actor: Actor, params, query, body):
        return 200, leads.list_contradictions(
            self.store, actor, params["project_id"],
            state=query.get("state") or None)

    def resolve_contradiction(self, actor: Actor, params, query, body):
        return 200, leads.resolve_contradiction(
            self.store, actor, params["contradiction_id"],
            resolved_by_ref=body.get("resolved_by_ref"))
