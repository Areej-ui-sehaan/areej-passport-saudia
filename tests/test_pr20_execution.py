"""PR-20 execution integrity (ADR 25): cover requires a verified
authorisation (citations are facts, not cover), auto-pick is
same-revision, duplicate sameness is factual, operators resolve,
incident review is independent, amendments preserve operator/source,
bounds are whole-day and never future, listings insertion-ordered."""
from datetime import timedelta

from app import actuals, cases, signing
from app.errors import ApiError
from app.seed import ISSUER_ORG
from app.util import now_dt
from tests.test_iteration6_status_holds import StatusFixture, iso

MET = [{"code": "READY", "description": "met (fictional)", "met": True}]


class TestPr20Execution(StatusFixture):
    def _record_decision(self, **kw):
        kw.setdefault("intent", "EXTERNAL_AUTHORISATION")
        kw.setdefault("issuer_org_id", ISSUER_ORG)
        kw.setdefault("external_ref", "A-20 (fictional)")
        kw.setdefault("effective_from", iso(now_dt() - timedelta(hours=2)))
        kw.setdefault("effective_to", iso(now_dt() + timedelta(hours=2)))
        kw.setdefault("conditions", MET)
        kw.setdefault("quantity_basis", "12000 L")
        return signing.record_decision(self.store, self.reviewer,
                                       revision_id=self.rev, **kw)

    # ------------------------------------------------------------- cover --
    def test_unverified_relied_decision_earns_no_cover(self):
        dec = self._record_decision()
        self.assertEqual(dec["verification_status"], "pending")
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="1 kL", source_ref="UNVER-1",
            relied_decision_id=dec["id"])
        self.assertIn("WITHOUT_AUTHORISATION", report["flags"])
        self.assertTrue(report["exception"])
        self.assertEqual(report["incident_review_status"], "required")
        # The citation itself is preserved as a fact.
        self.assertEqual(report["relied_decision_id"], dec["id"])

    def test_verified_relied_decision_covers(self):
        dec = signing.verify_decision(self.store, self.officer,
                                      self._record_decision()["id"])
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="1 kL", source_ref="VER-1",
            relied_decision_id=dec["id"])
        self.assertEqual(report["flags"], [])

    def test_auto_pick_same_revision_only(self):
        self.make_decision()
        rev2 = cases.add_revision(self.store, self.preparer,
                                  batch_id=self.batch["id"],
                                  change_reason="Scope revised (fictional)")
        on_rev2 = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=rev2["id"], bucket="NETWORK_MOVEMENT",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="1 kL", source_ref="REV2-20")
        self.assertIn("WITHOUT_AUTHORISATION", on_rev2["flags"])
        on_rev1 = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="1 kL", source_ref="REV1-20")
        self.assertNotIn("WITHOUT_AUTHORISATION", on_rev1["flags"])

    # ------------------------------------------------------------ duplicate --
    def test_duplicate_replay_with_different_facts_conflicts(self):
        first = self.execution(source="DUP-20",
                               ended=iso(now_dt() - timedelta(minutes=20)))
        with self.assertRaises(ApiError) as ctx:
            actuals.record_execution_report(
                self.store, self.preparer, batch_id=self.batch["id"],
                revision_id=self.rev, bucket="NETWORK_MOVEMENT",
                started_at=first["started_at"],
                ended_at=iso(now_dt() - timedelta(minutes=5)),
                quantity_raw="4.5 kL", source_ref="DUP-20",
                deviations_text="Spill observed (fictional)")
        self.assertEqual(ctx.exception.code, "EXECUTION_SOURCE_CONFLICT")

    def test_identical_replay_still_duplicate(self):
        first = self.execution(source="DUP-20B")
        again = self.execution(source="DUP-20B")
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], first["id"])

    # -------------------------------------------------------------- parties --
    def test_ghost_operator_refused(self):
        with self.assertRaises(ApiError) as ctx:
            actuals.record_execution_report(
                self.store, self.preparer, batch_id=self.batch["id"],
                revision_id=self.rev, bucket="NETWORK_MOVEMENT",
                started_at=iso(now_dt() - timedelta(minutes=30)),
                quantity_raw="1 kL", source_ref="GHOST-OP",
                operator_person_id="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            actuals.record_execution_report(
                self.store, self.preparer, batch_id=self.batch["id"],
                revision_id=self.rev, bucket="NETWORK_MOVEMENT",
                started_at=iso(now_dt() - timedelta(minutes=30)),
                quantity_raw="1 kL", source_ref="GHOST-OP2",
                operator_org_id="ORG-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")

    # ------------------------------------------------------- incident review --
    def test_self_review_refused_independent_review_ok(self):
        report = self.execution(source="SELFREV-1")  # no decision -> flagged
        with self.assertRaises(ApiError) as ctx:
            actuals.record_incident_review(
                self.store, self.preparer, report["id"],
                outcome_ref="SELF-20 (fictional)")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "REVIEWER_IS_REPORTER")
        reviewed = actuals.record_incident_review(
            self.store, self.officer, report["id"],
            outcome_ref="INC-20 (fictional)")
        self.assertEqual(reviewed["incident_review_status"], "reviewed")

    def test_review_of_unflagged_report_refused(self):
        self.make_decision()
        report = self.execution(source="CLEAN-20")
        self.assertEqual(report["flags"], [])
        with self.assertRaises(ApiError) as ctx:
            actuals.record_incident_review(
                self.store, self.officer, report["id"],
                outcome_ref="INC-20B (fictional)")
        self.assertEqual(ctx.exception.code, "INCIDENT_REVIEW_NOT_REQUIRED")

    # -------------------------------------------------------------- bounds --
    def test_date_only_bounds_whole_day(self):
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at="2020-01-01", ended_at="2020-01-02",
            quantity_raw="1 kL", source_ref="DATE-20")
        self.assertEqual(report["started_at"], "2020-01-01T00:00:00Z")
        self.assertEqual(report["ended_at"], "2020-01-03T00:00:00Z")

    def test_future_activity_refused(self):
        with self.assertRaises(ApiError) as ctx:
            actuals.record_execution_report(
                self.store, self.preparer, batch_id=self.batch["id"],
                revision_id=self.rev, bucket="NETWORK_MOVEMENT",
                started_at=iso(now_dt() + timedelta(days=1)),
                quantity_raw="1 kL", source_ref="FUT-20")
        self.assertEqual(ctx.exception.code, "EXECUTION_IN_FUTURE")

    # --------------------------------------------------------------- amend --
    def test_amend_preserves_operator_and_explicit_source(self):
        from app.seed import ASHA, EPC_ORG
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="1 kL", source_ref="",
            operator_person_id=ASHA, operator_org_id=EPC_ORG,
            operator_ref="Asha crew (fictional)")
        amended = actuals.amend_execution_report(
            self.store, self.officer, report["id"], quantity_raw="2 kL",
            source_ref="SRC-AMENDED-20")
        self.assertEqual(amended["operator_person_id"], ASHA)
        self.assertEqual(amended["operator_org_id"], EPC_ORG)
        self.assertEqual(amended["source_ref"], "SRC-AMENDED-20")
        self.assertEqual(amended["reported_by_person"], self.officer.person_id)

    # ------------------------------------------------------------ ordering --
    def test_execution_list_insertion_order_same_second(self):
        ids = [self.execution(source=f"ORD20-{i}")["id"] for i in range(4)]
        listed = [r["id"] for r in actuals.list_execution_reports(
            self.store, self.preparer, self.batch["id"])]
        self.assertEqual(listed, ids)

    # ----------------------------------------------------------------- pin --
    def test_exclusive_end_flagged(self):
        self.make_decision(start_h=-3, end_h=-1)
        end = now_dt() - timedelta(hours=1)
        report = actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso(end - timedelta(minutes=30)), ended_at=iso(end),
            quantity_raw="1 kL", source_ref="EXCL-20")
        self.assertIn("OUTSIDE_AUTHORISED_WINDOW", report["flags"])
