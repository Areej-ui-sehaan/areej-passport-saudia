"""PR-4 (Iteration 6) HTTP handlers: status, holds, escalation, actuals,
closeout, follow-up and disputes.  Extracted from the router so http_api.py
stays a thin registration/transport layer; Router inherits these methods.
"""
from __future__ import annotations

from . import actuals, closeout, disputes, escalation, followups, holds, status as statussvc
from .errors import validation


class Iter6Handlers:
    # --------------------------------------------------- PR-4 status/holds --
    def _status_kwargs(self, query, body):
        src = {**(body or {}), **(query or {})}
        def _bool(name, default=True):
            v = src.get(name, default)
            if isinstance(v, str):
                return v.strip().lower() in {"1", "true", "yes"}
            return bool(v)
        return {"revision_id": src.get("revision_id") or None,
                "as_of": src.get("as_of") or None,
                "event_class": src.get("event_class") or "",
                "source_available": _bool("source_available", True),
                "clock_uncertain": _bool("clock_uncertain", False),
                "history_gap": _bool("history_gap", False)}

    def batch_status(self, actor, params, query, body):
        return 200, statussvc.compute_status(
            self.store, actor, params["batch_id"], **self._status_kwargs(query, body))

    def list_statuses(self, actor, params, query, body):
        items = statussvc.list_statuses(
            self.store, actor, project_id=query.get("project_id") or None,
            as_of=query.get("as_of") or None, event_class=query.get("event_class") or "")
        return 200, {"items": items, "visible_count": len(items)}

    def create_snapshot(self, actor, params, query, body):
        return 201, statussvc.create_snapshot(
            self.store, actor, params["batch_id"], **self._status_kwargs(query, body))

    def list_snapshots(self, actor, params, query, body):
        return 200, {"items": statussvc.list_snapshots(self.store, actor, params["batch_id"])}

    def record_hold(self, actor, params, query, body):
        out = holds.record_hold(
            self.store, actor, batch_id=params["batch_id"],
            revision_id=body.get("revision_id"),
            scope_type=body.get("scope_type") or body.get("scope") or "BATCH",
            scope_id=body.get("scope_id"),
            kind=body.get("kind") or "concern", source=body.get("source") or "written",
            concern_text=body.get("concern_text") or body.get("reason") or "",
            source_event_ref=body.get("source_event_ref") or "",
            issuer_ref=body.get("issuer_ref") or "",
            issuer_person_id=body.get("issuer_person_id"),
            issuer_org_id=body.get("issuer_org_id"),
            contact_ref=body.get("contact_ref") or "", contact_route=body.get("contact_route") or "",
            occurred_at=body.get("occurred_at"), effective_from=body.get("effective_from"),
            effective_to=body.get("effective_to"),
            scope_uncertain=bool(body.get("scope_uncertain", False)),
            backup_ref=body.get("backup_ref") or "",
            backup_person_id=body.get("backup_person_id"),
            backup_org_id=body.get("backup_org_id"))
        return (200 if out.get("duplicate") else 201), out

    def confirm_hold(self, actor, params, query, body):
        return 200, holds.confirm_hold(
            self.store, actor, params["hold_id"],
            issuer_ref=body.get("issuer_ref") or "",
            issuer_person_id=body.get("issuer_person_id"),
            issuer_org_id=body.get("issuer_org_id"),
            effective_from=body.get("effective_from"),
            contact_ref=body.get("contact_ref") or "",
            contact_route=body.get("contact_route") or "",
            confirmation_ref=body.get("confirmation_ref") or "",
            acknowledged_by_person=body.get("acknowledged_by_person"),
            acknowledged_by_org=body.get("acknowledged_by_org"),
            acknowledgement_ref=body.get("acknowledgement_ref") or "")

    def acknowledge_hold(self, actor, params, query, body):
        return 200, holds.acknowledge_hold(
            self.store, actor, params["hold_id"],
            acknowledgement_ref=body.get("acknowledgement_ref") or "",
            acknowledged_by_person=body.get("acknowledged_by_person"),
            acknowledged_by_org=body.get("acknowledged_by_org"))

    def correct_hold_scope(self, actor, params, query, body):
        unc = body.get("scope_uncertain")
        scope_uncertain = None if unc is None else (
            unc.strip().lower() in {"1", "true", "yes"}
            if isinstance(unc, str) else bool(unc))
        return 200, holds.correct_hold_scope(
            self.store, actor, params["hold_id"],
            scope_type=body.get("scope_type") or body.get("scope") or "",
            scope_id=body.get("scope_id"),
            scope_uncertain=scope_uncertain,
            reason=body.get("reason") or "")

    def record_field_confirmation(self, actor, params, query, body):
        return 201, holds.record_field_confirmation(
            self.store, actor, params["hold_id"],
            cessation_status=body.get("cessation_status") or "",
            observed_at=body.get("observed_at"),
            recipient_ref=body.get("recipient_ref") or "",
            method=body.get("method") or "", source_ref=body.get("source_ref") or "",
            note=body.get("note") or "")

    def release_hold(self, actor, params, query, body):
        return 200, holds.release_hold(
            self.store, actor, params["hold_id"],
            release_kind=body.get("release_kind") or "",
            reason=body.get("reason") or "", basis_ref=body.get("basis_ref") or "",
            linked_decision_id=body.get("linked_decision_id"))

    def create_escalation(self, actor, params, query, body):
        return 201, escalation.create_escalation_notice(
            self.store, actor, params["hold_id"],
            recipient_ref=body.get("recipient_ref") or "",
            recipient_person_id=body.get("recipient_person_id"),
            recipient_org_id=body.get("recipient_org_id"),
            channel=body.get("channel") or "phone",
            required=bool(body.get("required_recipient", True)),
            backup_ref=body.get("backup_ref") or "",
            backup_person_id=body.get("backup_person_id"),
            backup_org_id=body.get("backup_org_id"),
            notice_type=body.get("notice_type") or "direct_contact",
            service_basis_ref=body.get("service_basis_ref") or "")

    def list_escalations(self, actor, params, query, body):
        return 200, {"items": escalation.list_escalation_notices(self.store, actor, params["hold_id"])}

    def record_escalation_attempt(self, actor, params, query, body):
        return 201, escalation.record_escalation_attempt(
            self.store, actor, params["notice_id"],
            channel=body.get("channel"), outcome=body.get("outcome") or "",
            attempted_at=body.get("attempted_at"),
            response_ref=body.get("response_ref") or "",
            failure_reason=body.get("failure_reason") or "",
            note=body.get("note") or "",
            backup_ref=body.get("backup_ref") or "",
            backup_person_id=body.get("backup_person_id"),
            backup_org_id=body.get("backup_org_id"))

    def acknowledge_escalation(self, actor, params, query, body):
        return 200, escalation.acknowledge_escalation(
            self.store, actor, params["notice_id"],
            method=body.get("method") or "", response_ref=body.get("response_ref") or "",
            acknowledged_by_person=body.get("acknowledged_by_person"),
            acknowledged_by_org=body.get("acknowledged_by_org"))

    def assign_backup(self, actor, params, query, body):
        return 200, escalation.assign_backup(
            self.store, actor, params["notice_id"],
            backup_ref=body.get("backup_ref") or "",
            backup_person_id=body.get("backup_person_id"),
            backup_org_id=body.get("backup_org_id"))

    def reconcile_escalation(self, actor, params, query, body):
        return 200, escalation.reconcile_escalation(
            self.store, actor, params["notice_id"],
            formal_notice_ref=body.get("formal_notice_ref") or "")

    # --------------------------------------------------- PR-20/21 actuals --
    def record_execution(self, actor, params, query, body):
        out = actuals.record_execution_report(
            self.store, actor, batch_id=params["batch_id"],
            revision_id=body.get("revision_id"), route=body.get("route") or "",
            bucket=body.get("bucket") or "", started_at=body.get("started_at"),
            ended_at=body.get("ended_at"),
            quantity_raw=body.get("quantity_raw") or body.get("quantity"),
            quantity_litres=body.get("quantity_litres"), unit=body.get("unit") or "L",
            quantity_basis=body.get("quantity_basis") or "",
            operator_ref=body.get("operator_ref") or "",
            operator_person_id=body.get("operator_person_id"),
            operator_org_id=body.get("operator_org_id"),
            receiving_point=body.get("receiving_point") or "",
            source_ref=body.get("source_ref") or "",
            deviations_text=body.get("deviations_text") or "",
            relied_decision_id=body.get("relied_decision_id"),
            direction=body.get("direction") or "observation")
        return (200 if out.get("duplicate") else 201), out

    def amend_execution(self, actor, params, query, body):
        return 201, actuals.amend_execution_report(
            self.store, actor, params["execution_id"],
            quantity_raw=body.get("quantity_raw") or body.get("quantity"),
            quantity_litres=body.get("quantity_litres"), unit=body.get("unit") or "L",
            started_at=body.get("started_at"), ended_at=body.get("ended_at"),
            source_ref=body.get("source_ref") or "",
            deviations_text=body.get("deviations_text") or "",
            quantity_basis=body.get("quantity_basis") or "",
            operator_ref=body.get("operator_ref") or "",
            receiving_point=body.get("receiving_point") or "",
            route=body.get("route") or "", bucket=body.get("bucket"),
            direction=body.get("direction"))

    def record_incident_review(self, actor, params, query, body):
        return 200, actuals.record_incident_review(
            self.store, actor, params["execution_id"],
            outcome_ref=body.get("outcome_ref") or "", note=body.get("note") or "")

    def create_closeout(self, actor, params, query, body):
        return 201, closeout.create_closeout(
            self.store, actor, params["batch_id"],
            revision_id=body.get("revision_id"),
            tolerance_litres_raw=body.get("tolerance_litres_raw"),
            tolerance_litres=body.get("tolerance_litres"),
            tolerance_percent=body.get("tolerance_percent"),
            tolerance_basis_ref=body.get("tolerance_basis_ref") or "",
            retained_observed_litres_raw=body.get("retained_observed_litres_raw")
            or body.get("retained_observed_litres"),
            retained_source_ref=body.get("retained_source_ref") or "",
            documented_change_litres_raw=body.get("documented_change_litres_raw")
            or body.get("documented_change_litres"),
            documented_change_basis_ref=body.get("documented_change_basis_ref") or "",
            exception_close=bool(body.get("exception_close", False)),
            exception_procedure_ref=body.get("exception_procedure_ref") or "",
            exception_reason=body.get("exception_reason") or "",
            exception_accepted_by_person=body.get("exception_accepted_by_person"))

    # --------------------------------------------------- PR-22 follow-up ----
    def create_followup_definition(self, actor, params, query, body):
        return 201, followups.create_definition(
            self.store, actor, project_id=body.get("project_id"),
            code=body.get("code") or "", title=body.get("title") or "",
            definition_ref=body.get("definition_ref") or "",
            window_days=body.get("window_days"),
            window_start=body.get("window_start"), window_end=body.get("window_end"),
            approved_by_person=body.get("approved_by_person"),
            approved_by_org=body.get("approved_by_org"))

    def list_followup_definitions(self, actor, params, query, body):
        if not query.get("project_id"):
            raise validation("project_id query parameter is required.")
        return 200, {"items": followups.list_definitions(
            self.store, actor, query["project_id"])}

    def assign_followup(self, actor, params, query, body):
        return 201, followups.assign_followup(
            self.store, actor, batch_id=params["batch_id"],
            definition_id=body.get("definition_id"),
            revision_id=body.get("revision_id"),
            window_start=body.get("window_start"), window_end=body.get("window_end"),
            assignee_person_id=body.get("assignee_person_id"),
            assignee_org_id=body.get("assignee_org_id"))

    def record_followup_outcome(self, actor, params, query, body):
        return 201, followups.record_outcome(
            self.store, actor, params["assignment_id"],
            outcome_code=body.get("outcome_code") or "",
            coverage_text=body.get("coverage_text") or "",
            source_ref=body.get("source_ref") or "",
            uncertainty_text=body.get("uncertainty_text") or "",
            competing_events=body.get("competing_events") or "",
            reviewer_person_id=body.get("reviewer_person_id"),
            reported_at=body.get("reported_at"),
            correction_of_id=body.get("correction_of_id"))

    # --------------------------------------------------- PR-23 disputes -----
    def create_dispute(self, actor, params, query, body):
        return 201, disputes.create_dispute(
            self.store, actor, batch_id=params["batch_id"],
            target_type=body.get("target_type") or "",
            target_id=body.get("target_id") or "",
            revision_id=body.get("revision_id"),
            challenger_person_id=body.get("challenger_person_id"),
            challenger_org_id=body.get("challenger_org_id"),
            counterstatement=body.get("counterstatement") or "",
            independent_reviewer_person_id=body.get("independent_reviewer_person_id"),
            independent_reviewer_org_id=body.get("independent_reviewer_org_id"),
            evidence_refs=body.get("evidence_refs") or body.get("evidence") or [],
            evidence_kinds=body.get("evidence_kinds"),
            closeout_run_id=body.get("closeout_run_id"))

    def add_dispute_evidence(self, actor, params, query, body):
        return 201, disputes.add_evidence(
            self.store, actor, params["dispute_id"],
            evidence_ref=body.get("evidence_ref") or "",
            evidence_kind=body.get("evidence_kind") or "reference")

    def record_counterstatement(self, actor, params, query, body):
        return 200, disputes.record_counterstatement(
            self.store, actor, params["dispute_id"],
            counterstatement=body.get("counterstatement") or "")

    def assign_dispute_reviewer(self, actor, params, query, body):
        return 200, disputes.assign_reviewer(
            self.store, actor, params["dispute_id"],
            independent_reviewer_person_id=body.get("independent_reviewer_person_id")
            or body.get("reviewer_person_id"),
            independent_reviewer_org_id=body.get("independent_reviewer_org_id")
            or body.get("reviewer_org_id"))

    def resolve_dispute(self, actor, params, query, body):
        return 200, disputes.resolve_dispute(
            self.store, actor, params["dispute_id"],
            outcome=body.get("outcome") or "",
            resolution_text=body.get("resolution_text") or "")

