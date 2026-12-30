"""PR-60 HTTP surface: the closed-loop flush probe (Delivery Plan §02).

The probe is a pre-sale exercise on a prospect's own records, so it is project-scoped and
gates on ``evidence_record`` (the action that lets somebody record external documents).
Every route is either a record of what was found or the report of what it means; nothing
here can mark a chain complete without a reference behind it, and nothing here converts
the result into a purchase recommendation.

Routes:

* ``POST /v1/projects/{project_id}/flush-probes`` — open a probe.
* ``GET  /v1/projects/{project_id}/flush-probes[?state=]`` — the probes and their findings.
* ``GET  /v1/projects/{project_id}/flush-probes/report`` — every probe, one summary.
* ``GET  /v1/flush-probes/{probe_id}`` — one probe with its records.
* ``POST /v1/flush-probes/{probe_id}/records`` — record one flush's five links.
* ``POST /v1/flush-probes/{probe_id}/close`` — close it; the report is the answer.
* ``GET  /v1/flush-probes/{probe_id}/report`` — what was found, what was missing.
"""
from __future__ import annotations

from . import probe, projects
from .auth import Actor
from .db import Store


class ProbeHandlers:
    def __init__(self, store: Store):
        self.store = store

    def open_probe(self, actor: Actor, params, query, body):
        projects.get_project(self.store, actor, params["project_id"])
        return 201, probe.open_probe(
            self.store, actor, project_id=params["project_id"],
            selection_basis=body.get("selection_basis"),
            selection_on=body.get("selection_on"),
            commissioning_lead_ref=body.get("commissioning_lead_ref") or "",
            asked_at=body.get("asked_at"))

    def list_probes(self, actor: Actor, params, query, body):
        return 200, probe.list_probes(self.store, actor, params["project_id"],
                                      state=query.get("state") or None)

    def project_report(self, actor: Actor, params, query, body):
        return 200, probe.project_report(self.store, actor, params["project_id"])

    def get_probe(self, actor: Actor, params, query, body):
        return 200, probe.get_probe(self.store, actor, params["probe_id"])

    def record_flush(self, actor: Actor, params, query, body):
        out = probe.record_flush(
            self.store, actor, params["probe_id"],
            label=body.get("label"), occurred_on=body.get("occurred_on"),
            links=body.get("links"), minutes_spent=body.get("minutes_spent"),
            basis_instrument_id=body.get("basis_instrument_id"),
            basis_lead_id=body.get("basis_lead_id"), extra=body)
        return 201, out

    def close_probe(self, actor: Actor, params, query, body):
        return 200, probe.close_probe(self.store, actor, params["probe_id"])

    def probe_report(self, actor: Actor, params, query, body):
        return 200, probe.report(self.store, actor, params["probe_id"])
