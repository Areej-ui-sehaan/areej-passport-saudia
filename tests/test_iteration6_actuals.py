"""PR-20 execution, PR-21 reconciliation, PR-22 follow-up, PR-23 disputes."""
import unittest
from datetime import timedelta

from app import actuals, cases, closeout, disputes, followups, signing, transport
from app import closeout as closeout_svc
from app.seed import ASHA, ISSUER_ORG, KABIR, MEERA, ROHAN, UTIL_ORG
from app.errors import ApiError
from app.util import now_dt
from tests.support import actor, project_id, seeded_store
from tests.test_iteration6_status_holds import StatusFixture, iso


class TestExecutions(StatusFixture):
    def test_activity_after_expiry_preserved_flagged_incident_review(self):
        self.make_decision(start_h=-3, end_h=-1)
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"], revision_id=self.rev,
            bucket="NETWORK_MOVEMENT", started_at=iso(now_dt()),
            quantity_raw="1 kL", source_ref="AFTER-EXPIRY-1",
            quantity_basis="Meter (fictional)", operator_ref="Operator (fictional)")
        self.assertIn("OUTSIDE_AUTHORISED_WINDOW", report["flags"])
        self.assertIn("AFTER_EXPIRY", report["flags"])
        self.assertEqual(report["incident_review_status"], "required")
        self.assertTrue(report["exception"])
        listed = actuals.list_execution_reports(self.store, self.preparer, self.batch["id"])
        self.assertEqual([r["id"] for r in listed], [report["id"]])
        reviewed = actuals.record_incident_review(
            self.store, self.officer, report["id"], outcome_ref="INC-1 (fictional)")
        self.assertEqual(reviewed["incident_review_status"], "reviewed")
        # Flags never rewrite the historical decision into an approval or refusal.
        decs = signing.list_decisions(self.store, self.preparer, self.rev)
        self.assertEqual(decs[0]["intent"], "EXTERNAL_AUTHORISATION")

    def test_no_authorisation_and_excess_are_admissible_but_flagged(self):
        no_auth = self.execution(source="NOAUTH-1")
        self.assertIn("WITHOUT_AUTHORISATION", no_auth["flags"])
        self.assertEqual(no_auth["incident_review_status"], "required")
        self.make_decision()
        excess = self.execution(qty="13 kL", source="EXCESS-1")
        # Cumulative prior (1,000 L) + 13,000 L exceeds the 12,000 L basis.
        self.assertIn("EXCEEDS_AUTHORISED_QUANTITY", excess["flags"])

    def test_duplicate_source_noop_and_conflicting_replay_refused(self):
        first = self.execution()
        again = self.execution()
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], first["id"])
        with self.assertRaises(ApiError) as ctx:
            self.execution(qty="9 kL")
        self.assertEqual(ctx.exception.code, "EXECUTION_SOURCE_CONFLICT")


class TestCloseout(StatusFixture):
    def test_seeded_b047_identity_balances(self):
        seeded_batch = self.store.q1(
            "SELECT batch_id AS id FROM consignments WHERE dispatch_ref LIKE 'D-NET-1%' "
            "ORDER BY rowid LIMIT 1")["id"]
        seeded_rev = self.store.q1(
            "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY revision_no LIMIT 1",
            (seeded_batch,))["id"]
        runs = closeout.list_closeouts(self.store, self.officer, seeded_batch)
        self.assertTrue(runs)
        run = closeout.create_closeout(
            self.store, self.officer, seeded_batch, revision_id=seeded_rev,
            tolerance_litres_raw="500 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)")
        self.assertEqual(run["outcome"], "COMPLETE")
        self.assertTrue(run["counts_as_complete"])
        self.assertEqual(run["network_litres"], "4500")
        self.assertEqual(run["off_site_accepted_litres"], "6800")
        self.assertEqual(run["retained_litres"], "700")
        self.assertEqual(run["unexplained_litres"], "0")
        self.assertEqual(run["returned_litres"], "200")
        identity = (int(run["network_litres"]) + int(run["off_site_accepted_litres"])
                    + int(run["retained_litres"]))
        self.assertEqual(identity, 12000)

    def test_missing_offsite_receipt_blocks_and_partial_remaining_explicit(self):
        cons = transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref="D-MISSING-RCPT", declared_litres_raw="7 kL",
            movement_basis="Off-site route (fictional)")
        self.assertEqual(cons["status"], "open")
        self.execution(bucket="RETAINED_OBSERVED", qty="5 kL", source="RETAINED-5K")
        run = closeout.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="100 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)")
        self.assertEqual(run["outcome"], "BLOCKED")
        codes = [b["code"] for b in run["blockers"]]
        self.assertIn("IN_TRANSIT_UNRESOLVED", codes)
        self.assertIn("OFFSITE_DESTINATION_EVIDENCE_MISSING", codes)
        self.assertEqual(run["in_transit_litres"], "7000")
        self.assertEqual(run["retained_litres"], "5000")  # explicit partial remainder
        self.assertFalse(run["counts_as_complete"])

    def test_beyond_tolerance_and_exception_closeout(self):
        self.execution(bucket="RETAINED_OBSERVED", qty="1 kL", source="RETAINED-1K")
        run = closeout.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="100 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)")
        self.assertEqual(run["outcome"], "BLOCKED")
        self.assertIn("UNEXPLAINED_BEYOND_TOLERANCE", [b["code"] for b in run["blockers"]])
        self.assertEqual(run["unexplained_litres"], "11000")
        exc = closeout.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="100 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)",
            exception_close=True, exception_procedure_ref="Approved exception procedure (fictional)",
            exception_reason="Evidence insufficient (fictional)")
        self.assertEqual(exc["outcome"], "EXCEPTION_CLOSED")
        self.assertFalse(exc["counts_as_complete"])
        self.assertEqual(exc["exception_accepted_by_person"], MEERA)
        # Without an approved procedure an exception close is refused.
        with self.assertRaises(ApiError):
            closeout.create_closeout(
                self.store, self.officer, self.batch["id"], revision_id=self.rev,
                tolerance_litres_raw="100 L",
                tolerance_basis_ref="Demo tolerance basis (fictional)",
                exception_close=True, exception_procedure_ref="",
                exception_reason="x")

    def test_duplicate_receipt_never_double_counts_closeout(self):
        cons = transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref="D-DUP", declared_litres_raw="7 kL",
            movement_basis="Off-site route (fictional)")
        transport.record_receipt(self.store, self.officer, consignment_id=cons["id"],
                                 receipt_ref="RCPT-DUP", accepted_litres_raw="6.8 kL",
                                 returned_litres_raw="0.2 kL",
                                 source="Receiving slip RS-DUP (fictional)")
        dup = transport.record_receipt(self.store, self.officer, consignment_id=cons["id"],
                                       receipt_ref="RCPT-DUP", accepted_litres_raw="6.8 kL",
                                       returned_litres_raw="0.2 kL",
                                       source="Receiving slip RS-DUP (fictional)")
        self.assertTrue(dup["duplicate"])
        self.execution(bucket="RETAINED_OBSERVED", qty="5.2 kL", source="RETAINED-52")
        run = closeout.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="0 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)")
        self.assertEqual(run["off_site_accepted_litres"], "6800")
        self.assertEqual(run["outcome"], "COMPLETE")


class CloseoutFixture(StatusFixture):
    def _complete_closeout(self):
        self.execution(bucket="RETAINED_OBSERVED", qty="12 kL", source="RETAINED-ALL")
        return closeout.create_closeout(
            self.store, self.officer, self.batch["id"], revision_id=self.rev,
            tolerance_litres_raw="0 L",
            tolerance_basis_ref="Demo tolerance basis (fictional)")


class TestFollowup(StatusFixture):
    def _definition_and_assignment(self, batch_id, code):
        definition = followups.create_definition(
            self.store, self.officer, project_id=self.pid, code=code,
            title="Observation window (fictional)",
            definition_ref="Utility-approved demo definition (fictional)", window_days=7)
        return followups.assign_followup(
            self.store, self.officer, batch_id=batch_id, definition_id=definition["id"],
            revision_id=self.rev, assignee_person_id=ROHAN)

    def test_declined_no_execution_is_no_exposure(self):
        dec = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="REFUSAL",
            issuer_org_id=UTIL_ORG, external_ref="REF-FU (fictional)")
        signing.verify_decision(self.store, self.officer, dec["id"])
        assignment = self._definition_and_assignment(self.batch["id"], "FU-DECLINED")
        self.assertEqual(assignment["derived_outcome_label"],
                         "No exposure under proposed route.")
        self.assertEqual(assignment["derived_outcome_code"], "NO_EXPOSURE")

    def test_missing_report_is_unknown_never_no_impact(self):
        assignment = self._definition_and_assignment(self.batch["id"], "FU-MISSING")
        self.assertEqual(assignment["derived_outcome_label"], "Unknown")
        self.assertEqual(assignment["derived_outcome_code"], "UNKNOWN")
        recorded = followups.record_outcome(
            self.store, self.preparer, assignment["id"], outcome_code="NO_IMPACT",
            coverage_text="Full week covered (fictional)", source_ref="OBS-1",
            reviewer_person_id=ROHAN)
        self.assertEqual(recorded["derived_outcome_label"], "No impact reported")
        first_id = recorded["outcomes"][0]["id"]
        corrected = followups.record_outcome(
            self.store, self.preparer, assignment["id"], outcome_code="IMPACT_OBSERVED",
            coverage_text="Correction: plume seen (fictional)", source_ref="OBS-2",
            competing_events="Storm inflow (fictional)", reviewer_person_id=MEERA,
            correction_of_id=first_id)
        self.assertEqual(corrected["derived_outcome_code"], "IMPACT_OBSERVED")
        self.assertEqual(len(corrected["correction_history"]), 2)
        self.assertFalse(corrected["outcomes"][0]["is_current"])
        self.assertTrue(corrected["outcomes"][1]["is_current"])


class TestDisputes(CloseoutFixture):
    def test_dispute_reopens_closed_preserves_closeout_and_independent_review(self):
        closeout = self._complete_closeout()
        self.assertEqual(closeout["outcome"], "COMPLETE")
        dispute = disputes.create_dispute(
            self.store, self.preparer, batch_id=self.batch["id"],
            target_type="closeout_run", target_id=closeout["id"],
            counterstatement="Gauge reading disputed (fictional)",
            evidence_refs=["EVD-GAUGE-1"])
        self.assertTrue(dispute["reopened_closeout"])
        notified = {n["person_id"] for n in dispute["notifications"]}
        self.assertEqual(notified, {ASHA, MEERA})  # both owners notified
        # Old closeout snapshot is untouched.
        again = closeout_svc.get_closeout(self.store, self.preparer, closeout["id"])
        self.assertEqual((again["outcome"], again["digest"], again["created_at"]),
                         (closeout["outcome"], closeout["digest"], closeout["created_at"]))
        # Challenger cannot be the independent reviewer or resolver.
        with self.assertRaises(ApiError) as ctx:
            disputes.assign_reviewer(self.store, self.officer, dispute["id"],
                                     independent_reviewer_person_id=ASHA)
        self.assertEqual(ctx.exception.code, "REVIEWER_MUST_BE_INDEPENDENT")
        assigned = disputes.assign_reviewer(
            self.store, self.officer, dispute["id"],
            independent_reviewer_person_id=KABIR, independent_reviewer_org_id=UTIL_ORG)
        self.assertEqual(assigned["status"], "under_review")
        with self.assertRaises(ApiError) as ctx2:
            disputes.resolve_dispute(self.store, self.preparer, dispute["id"],
                                     outcome="upheld", resolution_text="checked (fictional)")
        self.assertEqual(ctx2.exception.code, "OUT_OF_SCOPE")  # preparer holds no dispute_review action at all
        with_evidence = disputes.add_evidence(
            self.store, self.preparer, dispute["id"], evidence_ref="EVD-GAUGE-2")
        self.assertEqual(len(with_evidence["evidence"]), 2)
        resolved = disputes.resolve_dispute(
            self.store, self.records, dispute["id"], outcome="upheld",
            resolution_text="Counterstatement accepted (fictional)")
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["resolved_by_person"], KABIR)
        # Challenged signed/factual records were never rewritten.
        listed = actuals.list_execution_reports(self.store, self.preparer, self.batch["id"])
        self.assertEqual(listed[0]["quantity_litres"], "12000")
        self.assertTrue(self.store.verify_chain())

    def test_amending_report_after_closeout_creates_linked_dispute(self):
        closeout = self._complete_closeout()
        original = actuals.list_execution_reports(self.store, self.preparer, self.batch["id"])[0]
        amended = actuals.amend_execution_report(
            self.store, self.preparer, original["id"], quantity_raw="11 kL",
            source_ref="RETAINED-ALL#corrected")
        self.assertTrue(amended["reopened_closeout"])
        self.assertEqual(amended["retained_closeout_id"], closeout["id"])
        self.assertEqual(amended["correction_of_id"], original["id"])
        all_reports = actuals.list_execution_reports(self.store, self.preparer, self.batch["id"])
        self.assertEqual(len(all_reports), 2)  # original preserved beside correction
        dispute = disputes.get_dispute(self.store, self.officer, amended["dispute_id"])
        self.assertEqual(dispute["target_id"], amended["id"])
        still = closeout_svc.get_closeout(self.store, self.preparer, closeout["id"])
        self.assertEqual(still["digest"], closeout["digest"])


if __name__ == "__main__":
    unittest.main()
