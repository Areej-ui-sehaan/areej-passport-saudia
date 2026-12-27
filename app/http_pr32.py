"""PR-32 HTTP surface: the operations view and the alarm that blocks reliance.

The handlers stay thin — validation and the transaction live in
:mod:`app.operations` — but the naming is deliberate.  ``GET
/v1/operations/checks`` returns the whole operator view (checks, queue ages,
archive head comparison, expired grants, delivery failures, roster, fallbacks,
open incidents), because a view that has to be assembled from five endpoints is
a view that gets assembled wrongly at three in the morning.

``POST /v1/operations/dependencies/{key}/interrupt`` is the acceptance path:
it records the outage, alerts the staffed groups and blocks reliance in one
transaction.  ``POST /v1/operations/incidents/{id}/close`` is the only way back,
and it refuses while a required recipient has not acknowledged the alarm.
"""
from __future__ import annotations

from . import operations
from .auth import Actor
from .db import Store


class Pr32Handlers:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------------- the view --
    def operations_checks(self, actor: Actor, params, query, body):
        return 200, operations.snapshot(
            self.store, actor,
            at=query.get("at") or None)

    def operations_registry(self, actor: Actor, params, query, body):
        from . import auth as authsvc
        authsvc.check_action(self.store, actor, "search")
        return 200, {"checks": operations.registry(),
                     "groups": operations.GROUPS,
                     "thresholds": {
                         "queue_seconds": operations.QUEUE_THRESHOLD_SECONDS,
                         "ack_overdue_minutes": operations.ACK_OVERDUE_MINUTES,
                         "fallback_max_age_days": operations.FALLBACK_MAX_AGE_DAYS,
                         "grant_grace_minutes": operations.GRANT_GRACE_MINUTES,
                     },
                     "severity": operations.SEVERITY_LABELS}

    # ----------------------------------------------------------- incidents --
    def interrupt_dependency(self, actor: Actor, params, query, body):
        result = operations.interrupt(
            self.store, actor, params["dependency_key"],
            severity=body.get("severity", 1),
            summary=body.get("summary") or "",
            note=body.get("note") or "",
            detected_at=body.get("detected_at"),
            fallback_note=body.get("fallback_note") or "")
        return 201, result

    def close_operations_incident(self, actor: Actor, params, query, body):
        return 200, operations.close_incident(
            self.store, actor, params["incident_id"],
            closure_note=body.get("closure_note") or "",
            evidence_ref=body.get("evidence_ref") or "")

    def list_operations_incidents(self, actor: Actor, params, query, body):
        return 200, {"items": operations.list_incidents(
            self.store, actor, status=query.get("status") or None)}

    def get_operations_incident(self, actor: Actor, params, query, body):
        return 200, operations.get_incident(self.store, actor,
                                            params["incident_id"])

    # -------------------------------------------------------------- alerts --
    def list_operations_alerts(self, actor: Actor, params, query, body):
        return 200, {"items": operations.list_alerts(
            self.store, actor, status=query.get("status") or None,
            group_key=query.get("group") or None)}

    def acknowledge_operations_alert(self, actor: Actor, params, query, body):
        return 200, operations.acknowledge_alert(
            self.store, actor, params["alert_id"],
            acknowledgement_ref=body.get("acknowledgement_ref") or "",
            method=body.get("method") or "")

    # -------------------------------------------------------------- roster --
    def list_operations_contacts(self, actor: Actor, params, query, body):
        return 200, {"items": operations.list_contacts(
            self.store, actor, group_key=query.get("group") or None),
            "groups": operations.GROUPS}

    def register_operations_contact(self, actor: Actor, params, query, body):
        return 201, operations.register_contact(
            self.store, actor,
            group_key=body.get("group_key"),
            display_name=body.get("display_name"),
            channel=body.get("channel"),
            contact_ref=body.get("contact_ref"),
            person_id=body.get("person_id"),
            organisation_id=body.get("organisation_id"),
            staffed_from=body.get("staffed_from") or "00:00",
            staffed_to=body.get("staffed_to") or "23:59",
            days=body.get("days") or [],
            time_zone=body.get("time_zone") or "Asia/Kolkata",
            backup_contact_id=body.get("backup_contact_id"))

    def attest_operations_contact(self, actor: Actor, params, query, body):
        return 200, operations.attest_contact(
            self.store, actor, params["contact_id"],
            performed_by=body.get("performed_by"),
            performed_at=body.get("performed_at"),
            expected=body.get("expected"),
            observed=body.get("observed"),
            evidence_ref=body.get("evidence_ref"),
            approver=body.get("approver"),
            outcome=body.get("outcome") or "PASSED",
            release=body.get("release") or "pr-32",
            note=body.get("note") or "")

    def retire_operations_contact(self, actor: Actor, params, query, body):
        return 200, operations.retire_contact(
            self.store, actor, params["contact_id"],
            reason=body.get("reason") or "")

    # ----------------------------------------------------------- fallbacks --
    def list_operations_fallbacks(self, actor: Actor, params, query, body):
        return 200, {"items": operations.list_fallbacks(self.store, actor)}

    def set_operations_fallback(self, actor: Actor, params, query, body):
        return 200, operations.set_fallback(
            self.store, actor, params["dependency_key"],
            instruction=body.get("instruction"),
            instruction_ref=body.get("instruction_ref"),
            expires_at=body.get("expires_at"))

    def test_operations_fallback(self, actor: Actor, params, query, body):
        return 200, operations.test_fallback(
            self.store, actor, params["dependency_key"],
            performed_by=body.get("performed_by"),
            performed_at=body.get("performed_at"),
            expected=body.get("expected"),
            observed=body.get("observed"),
            evidence_ref=body.get("evidence_ref"),
            approver=body.get("approver"),
            outcome=body.get("outcome") or "PASSED",
            release=body.get("release") or "pr-32",
            note=body.get("note") or "")
