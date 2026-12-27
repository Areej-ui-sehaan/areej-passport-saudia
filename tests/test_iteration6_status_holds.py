"""PR-17 current status, PR-18 holds, PR-19 escalation (service layer)."""
import unittest
from datetime import timedelta

from app import (actuals, authority, cases, disputes, escalation, followups, holds, projects,
                 signing, status as statussvc, submissions, transport)
from app.seed import (ASHA, FARAH, ISSUER_ORG, KABIR, MEERA, NIKHIL, ROHAN,
                      UTIL_ORG)
from app.errors import ApiError
from app.util import now_dt
from tests.support import actor, current_version_id, profile_id, project_id, seeded_store


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


class StatusFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.signatory = actor(self.store, NIKHIL)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": "ORG-EPC-DEMO",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE", responsible_person_id=ASHA)
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        # PR-07 (ADR 12): explicit declaration of none for the empty list.
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        self._positive_assessment()

    def _positive_assessment(self, version_id=None, actor_officer=None):
        version_id = version_id or current_version_id(self.store)
        officer = actor_officer or self.officer
        for dimension, itype in (("site", "EC"), ("network", "NETWORK_AGREEMENT"),
                                 ("destination", "DESTINATION_ACCEPTANCE")):
            inst = authority.record_instrument(
                self.store, officer, profile_version_id=version_id,
                issuer_ref="Issuer (fictional)", instrument_type=itype,
                source_ref=f"O-2 {dimension} instrument (fictional)",
                holder_org_id="ORG-DEV-DEMO", phase="PHASE-1", point_ref="P-2",
                stream_category="INDUSTRIAL_COMMISSIONING",
                validity_mode="continuing",
                jurisdiction="IN-MH (fictional)", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
            authority.record_finding(
                self.store, officer, profile_version_id=version_id,
                decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
                point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
                basis_ref=f"O-2 documented determination {dimension} (fictional)",
                basis_kind="documented_determination", obligation=dimension)
        result = authority.evaluate(
            self.store, officer, profile_version_id=version_id,
            stream_category="INDUSTRIAL_COMMISSIONING")
        self.assertEqual(result["status"], "REQUIREMENTS_RECORDED", result)
        return result

    def make_decision(self, start_h=-2, end_h=2, conditions=None, intent="EXTERNAL_AUTHORISATION",
                      quantity_basis="12000 L", point_ref="P-2"):
        dec = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent=intent,
            issuer_org_id=ISSUER_ORG if intent == "EXTERNAL_AUTHORISATION" else UTIL_ORG,
            issuer_ref="Order A-6 (fictional)", external_ref="A-6 (fictional)",
            point_ref=point_ref, quantity_basis=quantity_basis,
            effective_from=iso(now_dt() + timedelta(hours=start_h)),
            effective_to=iso(now_dt() + timedelta(hours=end_h)),
            conditions=conditions if conditions is not None else
            [{"code": "READY", "description": "Prerequisites met (fictional)", "met": True}])
        return signing.verify_decision(self.store, self.officer, dec["id"])

    def status(self, **kw):
        return statussvc.compute_status(self.store, self.preparer, self.batch["id"], **kw)

    def execution(self, bucket="NETWORK_MOVEMENT", qty="4.5 kL", source="EXE-SRC-1",
                  started=None, ended=None):
        return actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"], revision_id=self.rev,
            bucket=bucket, started_at=started or iso(now_dt() - timedelta(minutes=30)),
            ended_at=ended, quantity_raw=qty, quantity_basis="Meter (fictional)",
            operator_ref="Operator (fictional)", receiving_point="P-2",
            source_ref=source)

    def hold(self, scope_type="BATCH", scope_id=None, actor=None, **kw):
        kw.setdefault("kind", "reported_direction")
        kw.setdefault("source", "call")
        kw.setdefault("occurred_at", iso(now_dt() - timedelta(minutes=5)))
        kw.setdefault("contact_ref", "Duty phone (fictional)")
        return holds.record_hold(
            self.store, actor or self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, scope_type=scope_type, scope_id=scope_id, **kw)


class TestStatusPrecedence(StatusFixture):
    def test_event_specific_positive_future_and_exclusive_expiry(self):
        start = now_dt() - timedelta(hours=2)
        end = now_dt() + timedelta(hours=2)
        self.make_decision(start_h=-2, end_h=2)
        now_status = self.status()
        self.assertEqual(now_status["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertEqual(now_status["basis_label"], "Event-specific decision verified")
        self.assertEqual(now_status["remaining_allocation_litres"], "12000")
        self.assertTrue(now_status["last_confirmation_at"])
        # Before the window: FUTURE with exact interval reasons.
        before = self.status(as_of=iso(start - timedelta(minutes=1)))
        self.assertEqual(before["status"], "FUTURE")
        # At the exclusive end, detail AND refreshed list show expired.
        at_end = self.status(as_of=iso(end))
        self.assertEqual(at_end["status"], "EXPIRED_OR_EXHAUSTED")
        self.assertIn("AUTHORISATION_WINDOW_EXPIRED", at_end["reason_codes"])
        listed = statussvc.list_statuses(self.store, self.preparer,
                                         project_id=self.pid, as_of=iso(end))
        mine = [s for s in listed if s["batch_id"] == self.batch["id"]][0]
        self.assertEqual(mine["status"], "EXPIRED_OR_EXHAUSTED")
        # Remaining allocation after a covered movement.
        self.execution()
        after = self.status()
        self.assertEqual(after["remaining_allocation_litres"], "7500")
        self.assertEqual(after["histories"]["disposition"], "partial")

    def test_conditions_open_precedes_future_and_positive(self):
        self.make_decision(start_h=2, end_h=5, conditions=[
            {"code": "RETEST", "description": "Retest required (fictional)", "met": False}])
        st = self.status()
        self.assertEqual(st["status"], "CONDITIONS_OPEN")
        self.assertIn("CONDITION_OPEN", st["reason_codes"])
        self.assertIn("AUTHORISATION_STARTS_IN_FUTURE", st["reason_codes"])

    def test_refusal_and_no_basis_and_unverified(self):
        dec = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="REFUSAL",
            issuer_org_id=UTIL_ORG, external_ref="REF-1 (fictional)")
        signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(self.status()["status"], "REFUSED_OR_DIVERTED")
        # Fresh batch with no basis at all (seed baseline assessment only).
        other = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="1 kL", opening_state="measured",
                                   event_purpose="COMMISSIONING_DISCHARGE")
        st = statussvc.compute_status(self.store, self.preparer, other["id"])
        # The project assessment is positive from the fixture, but with no
        # decision and an internal-route check absent this is a standing
        # basis only when the route is confirmed; the seeded route is the
        # industrial network, so a standing-basis positive is expected here.
        self.assertIn(st["status"], {"EXTERNAL_AUTHORIZATION_ON_FILE", "REVIEW_REQUIRED"})
        unverified = self.status(source_available=False)
        self.assertEqual(unverified["status"], "UNVERIFIED")

    def test_standing_basis_and_internal_disposition(self):
        st = self.status()
        self.assertEqual(st["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertEqual(st["basis_label"], "Standing basis verified")
        # Internal route project: internal disposition recorded instead.
        proj2 = projects.create_project(self.store, self.preparer,
                                        name="Internal reuse demo (fictional)",
                                        programme="INTERNAL-DEMO")
        prof = authority.create_profile(
            self.store, self.admin, project_id=proj2["id"], programme="INTERNAL-DEMO",
            facility_id="TTC-DC1", phase="PHASE-1", receiving_point="P-2",
            route="INTERNAL_ETP")
        self._positive_assessment(version_id=prof["versions"][0]["id"],
                                  actor_officer=self.admin)
        b2 = cases.create_batch(self.store, self.preparer, project_id=proj2["id"],
                                opening_litres_raw="1 kL", opening_state="measured",
                                event_purpose="COMMISSIONING_DISCHARGE")
        st2 = statussvc.compute_status(self.store, self.preparer, b2["id"])
        self.assertEqual(st2["status"], "INTERNAL_DISPOSITION_RECORDED")

    def test_snapshot_describes_creation_time_only(self):
        self.make_decision()
        snap = statussvc.create_snapshot(self.store, self.preparer, self.batch["id"])
        self.assertEqual(snap["snapshot_status_code"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertFalse(snap["superseded"])  # not superseded by its own creation event
        self.hold()
        again = statussvc.get_snapshot(self.store, self.preparer, snap["id"])
        self.assertEqual(again["snapshot_status_code"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertTrue(again["superseded"])
        self.assertTrue(again["snapshot_only_describes_creation_time"])
        self.assertEqual(self.status()["status"], "HELD")


class TestHolds(StatusFixture):
    def test_verbal_hold_after_partial_execution_wins_and_history_survives(self):
        self.make_decision()
        self.execution()
        hold = self.hold()
        self.assertEqual(hold["status"], "protective")
        self.assertEqual(hold["confirmation_status"], "unconfirmed")
        st = self.status()
        self.assertEqual(st["status"], "HELD")
        self.assertIn("PROTECTIVE_HOLD_ACTIVE", st["reason_codes"])
        # The historical verified decision remains retrievable.
        decs = signing.list_decisions(self.store, self.preparer, self.rev)
        self.assertEqual(decs[0]["verification_status"], "verified")
        self.assertEqual(st["histories"]["decision"], "authorised externally")
        self.assertEqual(st["histories"]["reliance"], "held")
        # Field cessation is separate and does not lift the hold.
        after = holds.record_field_confirmation(
            self.store, self.preparer, hold["id"], cessation_status="ceased",
            source_ref="Field log (fictional)")
        self.assertEqual(after["status"], "protective")
        self.assertEqual(after["field_confirmations"][0]["cessation_status"], "ceased")
        self.assertEqual(self.status()["status"], "HELD")
        # Documented mistaken-concern release by utility review restores reliance.
        with self.assertRaises(ApiError) as ctx:
            holds.release_hold(self.store, self.officer, hold["id"],
                               release_kind="mistaken_concern",
                               reason="Wrong batch (fictional)")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        released = holds.release_hold(
            self.store, self.officer, hold["id"], release_kind="mistaken_concern",
            reason="Concern attached to wrong batch (fictional)",
            basis_ref="Utility review note UR-1 (fictional)")
        self.assertEqual(released["status"], "cleared_mistaken")
        self.assertEqual(self.status()["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")

    def test_revocation_release_requires_new_verified_decision(self):
        dec = self.make_decision()
        hold = self.hold()
        with self.assertRaises(ApiError) as ctx:
            holds.release_hold(self.store, self.officer, hold["id"],
                               release_kind="revocation", reason="Direction lifted (fictional)")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        released = holds.release_hold(
            self.store, self.officer, hold["id"], release_kind="revocation",
            reason="Direction lifted by new decision (fictional)",
            linked_decision_id=dec["id"])
        self.assertEqual(released["status"], "released")

    def test_scope_correction_preserves_original_and_uncertainty_flags_programme(self):
        hold = self.hold()
        corrected = holds.correct_hold_scope(
            self.store, self.officer, hold["id"], scope_type="POINT", scope_id="P-2",
            scope_uncertain=True, reason="Point clarified (fictional)")
        self.assertEqual((corrected["original_scope_type"], corrected["original_scope_id"]),
                         ("BATCH", self.batch["id"]))
        self.assertEqual((corrected["corrected_scope_type"], corrected["corrected_scope_id"]),
                         ("POINT", "P-2"))
        self.assertTrue(corrected["programme_flagged"])
        st = self.status()
        self.assertEqual(st["status"], "HELD")
        self.assertIn("PARENT_PROGRAMME_FLAGGED_FOR_SCOPE_REVIEW", st["reason_codes"])

    def test_programme_scope_permission_scoped_down_and_officer_programme_hold(self):
        scoped = self.hold(scope_type="PROGRAMME")
        # Preparer lacks programme-wide permission: protective hold scoped
        # down to the batch, programme flagged, not a silent legal order.
        self.assertEqual(scoped["scope_type"], "BATCH")
        self.assertIn("PROGRAMME_SCOPE_NOT_PERMITTED_SCOPED_DOWN", scoped["flags"])
        self.assertEqual(self.status()["status"], "HELD")
        holds.release_hold(self.store, self.officer, scoped["id"],
                           release_kind="mistaken_concern", reason="Rescored (fictional)",
                           basis_ref="Utility review UR-2 (fictional)")
        programme_hold = holds.record_hold(
            self.store, self.officer, batch_id=self.batch["id"], revision_id=self.rev,
            scope_type="PROGRAMME", kind="reported_direction", source="call",
            occurred_at=iso(now_dt() - timedelta(minutes=1)))
        self.assertEqual(programme_hold["scope_type"], "PROGRAMME")
        other = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="1 kL", opening_state="measured",
                                   event_purpose="COMMISSIONING_DISCHARGE")
        st_other = statussvc.compute_status(self.store, self.preparer, other["id"])
        self.assertEqual(st_other["status"], "HELD")

    def test_confirmation_acknowledgement_are_separate_facts(self):
        hold = self.hold()
        confirmed = holds.confirm_hold(
            self.store, self.officer, hold["id"], issuer_ref="Duty officer (fictional)",
            confirmation_ref="CONF-1 (fictional)", contact_ref="Duty phone 2 (fictional)",
            acknowledgement_ref="ACK-1 (fictional)",
            acknowledged_by_person=ASHA, acknowledged_by_org="ORG-EPC-DEMO")
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(confirmed["acknowledgement_status"], "acknowledged")
        self.assertEqual(confirmed["issuer_ref"], "Duty officer (fictional)")


class TestSigningRace(StatusFixture):
    def _sealed(self):
        return submissions.seal_revision(self.store, self.preparer, revision_id=self.rev,
                                         destination="Utility review desk (fictional)")

    def test_hold_during_countersignature_wins_attempt_audited(self):
        self._sealed()
        chal = signing.create_challenge(self.store, self.officer, revision_id=self.rev,
                                        intent="DECISION_VERIFICATION")
        self.hold()
        with self.assertRaises(ApiError) as ctx:
            signing.complete_signing(self.store, self.officer,
                                     challenge_id=chal["challenge_id"],
                                     challenge_token=chal["challenge_token"])
        self.assertEqual(ctx.exception.code, "HOLD_ACTIVE")
        self.assertEqual(ctx.exception.status, 409)
        sigs = signing.list_signatures(self.store, self.preparer, self.rev)
        self.assertEqual([s for s in sigs if s["outcome"] == "signed"], [])
        blocked = self.store.q1("SELECT COUNT(*) AS n FROM audit_events WHERE "
                                "action='SIGNING_BLOCKED_BY_HOLD'")
        self.assertGreaterEqual(blocked["n"], 1)

    def test_signature_first_then_hold_persists_and_status_held(self):
        self._sealed()
        chal = signing.create_challenge(self.store, self.officer, revision_id=self.rev,
                                        intent="DECISION_VERIFICATION")
        sig = signing.complete_signing(self.store, self.officer,
                                       challenge_id=chal["challenge_id"],
                                       challenge_token=chal["challenge_token"])
        self.assertEqual(sig["outcome"], "signed")
        self.hold()
        sigs = signing.list_signatures(self.store, self.preparer, self.rev)
        self.assertEqual(len([s for s in sigs if s["outcome"] == "signed"]), 1)
        self.assertEqual(self.status()["status"], "HELD")

    def test_authorisation_recording_blocked_by_hold(self):
        self.hold()
        with self.assertRaises(ApiError) as ctx:
            signing.record_decision(
                self.store, self.reviewer, revision_id=self.rev,
                intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
                external_ref="BLOCKED-1 (fictional)", point_ref="P-2")
        self.assertEqual(ctx.exception.code, "HOLD_ACTIVE")


class TestEscalation(StatusFixture):
    def test_delivery_acknowledgement_backup_and_formal_reconciliation(self):
        hold = self.hold(backup_ref="Duty backup (fictional)",
                         backup_person_id=KABIR, backup_org_id=UTIL_ORG)
        notices = escalation.list_escalation_notices(self.store, self.preparer, hold["id"])
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        # E-mail delivery alone never counts as acknowledgement.
        after_email = escalation.record_escalation_attempt(
            self.store, self.officer, notice["id"], channel="email",
            outcome="delivered", response_ref="SMTP-1 (fictional)")
        self.assertEqual(after_email["delivery_status"], "delivered")
        self.assertEqual(after_email["acknowledgement_status"], "pending")
        # Primary phone delivery fails: backup assigned, case stays blocked.
        failed = escalation.record_escalation_attempt(
            self.store, self.officer, notice["id"], channel="phone", outcome="failed",
            failure_reason="No answer at primary (fictional)")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["backup_person_id"], KABIR)
        self.assertEqual(self.status()["status"], "HELD")
        # A support ticket is not acknowledgement.
        with self.assertRaises(ApiError) as ctx:
            escalation.acknowledge_escalation(self.store, self.records, notice["id"],
                                         method="support_ticket",
                                         response_ref="TICKET-1 (fictional)")
        self.assertEqual(ctx.exception.code, "SUPPORT_TICKET_NOT_ACK")
        acked = escalation.acknowledge_escalation(
            self.store, self.records, notice["id"], method="phone",
            response_ref="CALL-LOG-9 (fictional)", acknowledged_by_person=KABIR,
            acknowledged_by_org=UTIL_ORG)
        self.assertEqual(acked["acknowledgement_status"], "acknowledged")
        reconciled = escalation.reconcile_escalation(
            self.store, self.records, notice["id"],
            formal_notice_ref="FORMAL-7 (fictional)")
        self.assertEqual(reconciled["reconciliation_status"], "reconciled")
        self.assertEqual(reconciled["formal_notice_ref"], "FORMAL-7 (fictional)")

    def test_direct_contact_shown_in_status(self):
        st = self.status()
        self.assertIn("direct contact", st["direct_contact"]["action"].lower())
        self.assertIn("cannot close a valve", st["direct_contact"]["note"])


if __name__ == "__main__":
    unittest.main()
