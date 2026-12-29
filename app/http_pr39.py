"""PR-39 HTTP surface: incident clocks, log retention and DPDP state.

The handlers stay thin: validation and the transaction live in
:mod:`app.incidents`.  ``GET /v1/incidents/clocks`` is the operator view — each
incident with its own remaining time and each kind's own workflow — because the
whole point of the row is that the two clocks are *separate*.
"""
from __future__ import annotations

from . import incidents
from .auth import Actor
from .db import Store


class Pr39Handlers:
    def __init__(self, store: Store):
        self.store = store

    # ----------------------------------------------------------- incidents --
    def list_incidents(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"items": incidents.list_incidents(
            self.store, status=query.get("status") or None,
            kind=query.get("kind") or None,
            project_id=query.get("project_id") or None, actor=actor),
            "kinds": incidents.KIND_LABELS,
            "disclosure": {"scoped_to_actor": True,
                           "rule": incidents.disclosure_matrix()["roles"]}}

    def raise_incident(self, actor: Actor, params, query, body):
        return 201, incidents.raise_incident(
            self.store, actor, kind=body.get("kind") or "",
            project_id=body.get("project_id"),
            noticed_at=body.get("noticed_at"),
            noticed_by_person=body.get("noticed_by_person"),
            notice_channel=body.get("notice_channel") or "",
            note=body.get("note") or "",
            preserved_classes=body.get("preserved_classes"))

    def get_incident(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, incidents.disclose_incident(self.store, actor,
                                               params["incident_id"])

    def qualify_incident(self, actor: Actor, params, query, body):
        return 201, incidents.qualify_incident(
            self.store, actor, params["incident_id"],
            state=body.get("state") or "",
            criteria=body.get("criteria"),
            basis_ref=body.get("basis_ref") or "",
            assessed_by_person=body.get("assessed_by_person"))

    def list_qualifications(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"items": incidents.qualification_history(
            self.store, params["incident_id"])}

    def disclosure_matrix(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, incidents.disclosure_matrix()

    def notify_incident(self, actor: Actor, params, query, body):
        return 200, incidents.notify_incident(
            self.store, actor, params["incident_id"],
            notification_ref=body.get("notification_ref") or "",
            channel=body.get("channel") or "",
            notified_at=body.get("notified_at"))

    def close_incident(self, actor: Actor, params, query, body):
        return 200, incidents.close_incident(
            self.store, actor, params["incident_id"],
            closure_ref=body.get("closure_ref") or "",
            note=body.get("note") or "")

    def incident_clocks(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, incidents.snapshot(self.store, at=query.get("at") or None,
                                       actor=actor)

    # -------------------------------------------------- log retention --
    def list_log_obligations(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"items": incidents.log_obligations(self.store),
                     "versions": incidents.retention_history(self.store),
                     "preservation": incidents.preservation(
                         self.store, at=query.get("at") or None),
                     "as_of_declaration": incidents.log_obligation_at(
                         self.store, "security_log",
                         at=query.get("at") or None)}

    def request_log_disposal(self, actor: Actor, params, query, body):
        return 201, incidents.request_log_disposal(
            self.store, actor, log_class=body.get("log_class"),
            basis_ref=body.get("basis_ref") or "",
            at=body.get("at"))

    def list_log_disposals(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"items": incidents.log_disposals(
            self.store, log_class=query.get("log_class") or None)}

    def declare_log_obligation(self, actor: Actor, params, query, body):
        return 200, incidents.declare_log_obligation(
            self.store, actor, log_class=body.get("log_class"),
            days=body.get("days"), basis_ref=body.get("basis_ref") or "",
            effective_from=body.get("effective_from"),
            organisation_id=body.get("organisation_id"))

    # ------------------------------------------------------------- DPDP --
    def list_provisions(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, incidents.provisions(self.store, at=query.get("at") or None)

    def declare_provision(self, actor: Actor, params, query, body):
        return 201, incidents.declare_provision(
            self.store, actor, provision_ref=body.get("provision_ref"),
            title=body.get("title") or "", version=body.get("version") or "",
            basis_ref=body.get("basis_ref") or "",
            commenced_on=body.get("commenced_on"),
            supersedes_id=body.get("supersedes_id"))

    def minimisation(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        scan = incidents.minimisation_scan(self.store)
        scan["collection_rules"] = {
            "note_patterns": [label for label, _pattern
                              in incidents._NOTE_PATTERNS],
            "enforced_at": "raise, close",
            "refusal_code": "NOTE_NOT_MINIMAL"}
        return 200, scan
