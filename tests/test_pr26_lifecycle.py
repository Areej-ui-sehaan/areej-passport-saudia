"""PR-26 amendment (PRD 23): schedule dimensions, unresolved obligations,
owner-approved disposition with disposal evidence, conflict referral and a
restore that applies the ledger.

Acceptance carried forward: cancel a contract during an unresolved hold; the
required records remain retrievable; one owner cannot lift another owner's
hold.  This file pins the PRD sentences those acceptance tests do not reach.
"""
from app import projects, retention
from app.errors import ApiError
from app.seed import EPC_ORG, FARAH, KABIR, UTIL_ORG
from tests.test_pr26_retention import RetentionFixture


class LifecycleFixture(RetentionFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.batch["id"]

    def request(self, actor_obj=None, **kw):
        kw.setdefault("batch_id", self.batch_id)
        kw.setdefault("request_kind", "RETIREMENT")
        kw.setdefault("reason", "Retention period complete (fictional)")
        return retention.request_disposition(self.store, actor_obj or self.records,
                                             **kw)

    def approve(self, disposition_id, actor_obj=None, **kw):
        return retention.approve_disposition(
            self.store, actor_obj or self.admin, disposition_id, **kw)

    def execute(self, disposition_id, actor_obj=None):
        return retention.execute_disposition(
            self.store, actor_obj or self.records, disposition_id)

    def audit_actions(self, entity_id):
        return {row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_id=?", (entity_id,))}


class TestScheduleDimensions(LifecycleFixture):
    def test_schedule_names_the_instrument_that_creates_the_rule(self):
        with self.assertRaises(ApiError) as ctx:
            self.schedule(instrument="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        stored = self.schedule(instrument="MPCB consent condition 4 (fictional)")
        self.assertEqual(stored["instrument"],
                         "MPCB consent condition 4 (fictional)")
        self.assertIn(stored["instrument"],
                      [row["instrument"] for row in
                       retention.list_schedules(self.store, self.records, self.pid)])

    def test_trigger_date_accompanies_only_an_explicit_trigger(self):
        pinned = self.schedule(trigger_date="2026-12-01")
        self.assertEqual(pinned["trigger_date"], "2026-12-01T00:00:00Z")
        state = self.obligations()
        row = [o for o in state["obligations"]
               if o["schedule_id"] == pinned["id"]][0]
        self.assertEqual(row["trigger_at"], "2026-12-01T00:00:00Z")
        with self.assertRaises(ApiError) as ctx:
            self.schedule(record_class="EVIDENCE_ORIGINALS",
                          trigger_kind="CASE_CLOSED",
                          trigger_date="2026-12-01")
        self.assertEqual(ctx.exception.code, "TRIGGER_DATE_CONFLICT")
        with self.assertRaises(ApiError) as ctx:
            self.schedule(record_class="EVIDENCE_ORIGINALS",
                          trigger_date="01/12/2026")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")

    def test_ict_logs_keep_the_rolling_180_day_minimum(self):
        with self.assertRaises(ApiError) as ctx:
            self.schedule(record_class="ACCESS_LOGS", minimum_days=30,
                          instrument="CERT-In Directions 70B (fictional)")
        self.assertEqual(ctx.exception.code, "LOG_RETENTION_BELOW_DIRECTION")
        self.assertEqual(ctx.exception.extra["minimum_days"], 180)
        kept = self.schedule(record_class="ACCESS_LOGS", minimum_days=180,
                             instrument="CERT-In Directions 70B (fictional)")
        self.assertEqual(kept["minimum_days"], 180)
        # PRD 23: the log floor is not a blanket three-year rule for the
        # passport itself.
        self.assertEqual(self.schedule(record_class="CASE_RECORD",
                                       minimum_days=30)["minimum_days"], 30)

    def test_research_use_is_restricted_and_never_a_default_grant(self):
        with self.assertRaises(ApiError) as ctx:
            self.schedule(record_class="RESEARCH_EXTRACT",
                          disclosure_status="shared", minimum_days=365)
        self.assertEqual(ctx.exception.code, "RESEARCH_EXTRACT_MUST_BE_RESTRICTED")
        queue = retention.classification_queue(self.store, self.records, self.pid)
        self.assertFalse(queue["research_grant"])
        self.schedule(record_class="RESEARCH_EXTRACT", disclosure_status="restricted",
                      minimum_days=365,
                      instrument="Research authorisation RA-1 (fictional)")
        queue = retention.classification_queue(self.store, self.records, self.pid)
        self.assertTrue(queue["research_grant"])


class TestClassificationAndReviews(LifecycleFixture):
    def test_missing_classification_appears_in_an_exception_queue(self):
        queue = retention.classification_queue(self.store, self.records, self.pid)
        self.assertFalse(queue["complete"])
        classes = {row["record_class"] for row in queue["exceptions"]}
        self.assertEqual(classes, set(retention.present_classes(self.store,
                                                                self.batch)))
        for row in queue["exceptions"]:
            self.assertEqual(row["status"], "UNCLASSIFIED")
            self.assertFalse(row["research_grant"])
        for record_class in classes:
            self.schedule(record_class=record_class)
        queue = retention.classification_queue(self.store, self.records, self.pid)
        self.assertTrue(queue["complete"])
        self.assertEqual(queue["queue_size"], 0)

    def test_unresolved_obligation_is_held_for_review_not_disposed(self):
        self.schedule(record_class="CASE_RECORD", minimum_days=0)
        state = self.obligations()
        self.assertIn("EVIDENCE_ORIGINALS", state["unresolved"])
        self.assertFalse(state["disposition_allowed"])
        result = self.request()
        self.assertEqual(result["outcome"], "RETAINED")
        self.assertEqual(result["state"], "under_review")
        self.assertTrue(result["reviews"])
        self.assertEqual({r["record_class"] for r in result["reviews"]},
                         set(state["unresolved"]))
        for review in result["reviews"]:
            self.assertEqual(review["status"], "open")
            self.assertTrue(review["accountable_person"])
            self.assertTrue(review["review_due_at"])
        self.assertTrue(all(row["action"] == "RETENTION_HELD"
                            for row in result["log"]))
        self.assertTrue(any("UNRESOLVED" in row["basis_ref"]
                            for row in result["log"]))
        reviews = retention.list_reviews(self.store, self.records,
                                         batch_id=self.batch_id)
        self.assertTrue(reviews)
        self.assertIn("RETENTION_REVIEW_OPENED", self.audit_actions(reviews[0]["id"]))

    def test_review_is_escalated_to_the_accountable_officer(self):
        projects.set_party(self.store, self.admin, self.pid, "designated_reviewer",
                           {"organisation_id": UTIL_ORG, "person_id": KABIR,
                            "delegation_ref": "Utility records delegation (fictional)"})
        review = retention.raise_review(
            self.store, self.records, batch_id=self.batch_id,
            record_class="EVIDENCE_ORIGINALS",
            reason="Disputed retention of laboratory originals (fictional)")
        self.assertEqual(review["accountable_person"], KABIR)
        self.assertEqual(review["accountable_org"], UTIL_ORG)
        self.assertTrue(review["review_due_at"])
        again = retention.raise_review(
            self.store, self.records, batch_id=self.batch_id,
            record_class="EVIDENCE_ORIGINALS", reason="Duplicate (fictional)")
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], review["id"])

    def test_review_cannot_close_without_a_decided_schedule(self):
        review = retention.raise_review(
            self.store, self.records, batch_id=self.batch_id,
            record_class="SIGNER_IDENTITY",
            reason="No mandate retention decision (fictional)")
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_review(self.store, self.records, review["id"],
                                     resolution="Considered resolved")
        self.assertEqual(ctx.exception.code, "REVIEW_NEEDS_SCHEDULE")
        self.assertEqual(ctx.exception.extra["record_class"], "SIGNER_IDENTITY")
        schedule = self.schedule(record_class="SIGNER_IDENTITY")
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_review(self.store, self.records, review["id"],
                                     resolution="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        resolved = retention.resolve_review(
            self.store, self.records, review["id"],
            resolution="Mandate proof retained under the pilot schedule")
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["schedule_id"], schedule["id"])
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_review(self.store, self.records, review["id"],
                                     resolution="Again")
        self.assertEqual(ctx.exception.code, "RETENTION_REVIEW_ALREADY_RESOLVED")


class TestApprovalAndExecution(LifecycleFixture):
    def authorised(self):
        self.schedule_all(minimum_days=0)
        result = self.request()
        self.assertEqual(result["outcome"], "AUTHORISED")
        self.assertEqual(result["state"], "awaiting_approval")
        return result

    def test_authorised_disposition_waits_for_an_owner(self):
        result = self.authorised()
        self.assertIsNone(result["approved_at"])
        with self.assertRaises(ApiError) as ctx:
            self.execute(result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_NOT_APPROVED")
        self.assertEqual(ctx.exception.extra["state"], "awaiting_approval")

    def test_the_requester_cannot_approve_their_own_retirement(self):
        result = self.authorised()
        with self.assertRaises(ApiError) as ctx:
            self.approve(result["id"], actor_obj=self.records)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "SELF_APPROVAL_REFUSED")

    def test_a_party_owner_approves_and_the_approval_is_logged(self):
        result = self.authorised()
        approved = self.approve(result["id"], note="Owner sign-off (fictional)")
        self.assertEqual(approved["state"], "approved")
        self.assertEqual(approved["approved_by_person"], FARAH)
        self.assertEqual(approved["approved_by_org"], EPC_ORG)
        self.assertEqual(approved["approval_note"], "Owner sign-off (fictional)")
        self.assertIn("DISPOSITION_APPROVED",
                      {row["action"] for row in approved["log"]})
        self.assertIn("DISPOSITION_APPROVED", self.audit_actions(result["id"]))
        with self.assertRaises(ApiError) as ctx:
            self.approve(result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_NOT_AWAITING_APPROVAL")

    def test_execution_writes_the_disposal_certificate(self):
        result = self.authorised()
        self.approve(result["id"])
        executed = self.execute(result["id"])
        self.assertEqual(executed["state"], "executed")
        self.assertEqual(executed["checked_at"], "execution")
        certificate = executed["certificate"]
        self.assertTrue(certificate["id"].startswith("DSC-"))
        self.assertEqual(len(certificate["ledger_digest"]), 64)
        self.assertIn("RECORDS_DISPOSED",
                      {row["action"] for row in executed["log"]})
        self.assertIn("DISPOSITION_EXECUTED", self.audit_actions(result["id"]))
        evidence = retention.get_certificate(self.store, self.records, result["id"])
        disposed = {row["record_class"]: row for row in evidence["disposed"]}
        self.assertIn("EVIDENCE_ORIGINALS", disposed)
        self.assertEqual(disposed["EVIDENCE_ORIGINALS"]["logical_records"], 1)
        self.assertEqual(evidence["ledger_digest"],
                         certificate["ledger_digest"])
        self.assertTrue(evidence["backup_state"]["restore_applies_ledger"])
        self.assertGreater(evidence["backup_state"]["backup_expires_at"],
                           evidence["executed_at"])

    def test_a_hold_placed_after_approval_stops_the_execution(self):
        result = self.authorised()
        self.approve(result["id"])
        hold = self.preservation_hold(self.admin, reason="Late preservation (fictional)")
        blocked = self.execute(result["id"])
        self.assertEqual(blocked["state"], "blocked")
        self.assertEqual(blocked["checked_at"], "execution")
        self.assertIsNone(blocked["certificate"])
        self.assertIn("RETENTION_HELD_IN_FLIGHT",
                      {row["action"] for row in blocked["log"]})
        self.assertIn("DISPOSITION_EXECUTION_BLOCKED",
                      self.audit_actions(result["id"]))
        with self.assertRaises(ApiError) as ctx:
            retention.get_certificate(self.store, self.records, result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_NOT_EXECUTED")
        # Releasing the hold does not silently revive the blocked disposition.
        retention.release_preservation_hold(
            self.store, self.admin, hold["id"], reason="Owner release (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.execute(result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_NOT_APPROVED")
        fresh = self.request()
        self.approve(fresh["id"])
        self.assertEqual(self.execute(fresh["id"])["state"], "executed")

    def test_approval_is_refused_when_obligations_bind_again(self):
        result = self.authorised()
        self.preservation_hold(self.admin, reason="Placed after approval (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.approve(result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_BLOCKED")

    def test_certificate_requires_an_executed_disposition(self):
        result = self.authorised()
        with self.assertRaises(ApiError) as ctx:
            retention.get_certificate(self.store, self.records, result["id"])
        self.assertEqual(ctx.exception.code, "DISPOSITION_NOT_EXECUTED")
        self.assertEqual(ctx.exception.extra["state"], "awaiting_approval")


class TestConflictingInstructions(LifecycleFixture):
    def conflict(self):
        self.schedule_all(minimum_days=0)
        hold = self.preservation_hold(self.admin,
                                      reason="Utility hold during cancellation (fictional)")
        result = self.request()  # utility records officer seeks retirement
        self.assertEqual(result["outcome"], "RETAINED")
        self.assertIsNotNone(result["conflict"])
        return hold, result

    def test_a_conflict_is_logged_referred_and_segregated(self):
        hold, result = self.conflict()
        conflict = result["conflict"]
        self.assertEqual(conflict["referred_to_org_id"], EPC_ORG)
        self.assertEqual(conflict["hold_ids"], [hold["id"]])
        self.assertTrue(conflict["holds_active"])
        self.assertFalse(conflict["may_resolve"])
        self.assertNotIn(UTIL_ORG, conflict["segregated_to"])
        self.assertIn("RETENTION_CONFLICT_REFERRED",
                      self.audit_actions(conflict["id"]))
        # The records are preserved, not deleted.
        self.assertTrue(result["records_retrievable"])
        listed = retention.list_conflicts(self.store, self.records,
                                          batch_id=self.batch_id)
        self.assertEqual(listed[0]["id"], conflict["id"])
        # The organisation that sought retirement cannot keep reading.
        with self.assertRaises(ApiError) as ctx:
            retention.retrieve_records(self.store, self.records,
                                       batch_id=self.batch_id)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "ACCESS_SEGREGATED")
        self.assertEqual(ctx.exception.extra["referred_to_org_id"], EPC_ORG)
        # The hold owner can still produce the required records.
        owner_view = retention.retrieve_records(self.store, self.admin,
                                                batch_id=self.batch_id)
        self.assertTrue(owner_view["retrievable"])
        self.assertTrue(owner_view["access"]["segregated"])
        self.assertTrue(owner_view["records"]["EVIDENCE_ORIGINALS"]
                        ["original_bytes_retained"])

    def test_only_the_referred_org_resolves_the_conflict(self):
        hold, result = self.conflict()
        conflict = result["conflict"]
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_conflict(
                self.store, self.records, conflict["id"],
                resolution="Requester closing its own conflict")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "NOT_REFERRED_ORG")
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_conflict(self.store, self.admin, conflict["id"],
                                       resolution="Owner closing early")
        self.assertEqual(ctx.exception.code, "HOLD_STILL_ACTIVE")
        self.assertEqual(ctx.exception.extra["hold_ids"], [hold["id"]])
        retention.release_preservation_hold(
            self.store, self.admin, hold["id"], reason="Owner release (fictional)")
        resolved = retention.resolve_conflict(
            self.store, self.admin, conflict["id"],
            resolution="Referral closed against the released hold (fictional)")
        self.assertEqual(resolved["status"], "resolved")
        self.assertFalse(resolved["holds_active"])
        self.assertIn("RETENTION_CONFLICT_RESOLVED",
                      self.audit_actions(conflict["id"]))
        with self.assertRaises(ApiError) as ctx:
            retention.resolve_conflict(self.store, self.admin, conflict["id"],
                                       resolution="Again")
        self.assertEqual(ctx.exception.code, "CONFLICT_ALREADY_RESOLVED")
        # Reading is no longer segregated once the referral is resolved.
        self.assertTrue(retention.retrieve_records(
            self.store, self.records, batch_id=self.batch_id)["retrievable"])

    def test_a_second_owner_cannot_lift_the_hold_that_caused_the_conflict(self):
        hold, result = self.conflict()
        with self.assertRaises(ApiError) as ctx:
            retention.release_preservation_hold(
                self.store, self.records, hold["id"],
                reason="Requester release (fictional)")
        self.assertEqual(ctx.exception.code, "FOREIGN_RETENTION_HOLD")
        self.assertTrue(retention.active_conflict(self.store, self.batch_id))


class TestRestoreAndLedger(LifecycleFixture):
    def executed(self):
        self.schedule_all(minimum_days=0)
        result = self.request()
        self.approve(result["id"])
        return self.execute(result["id"])

    def test_restore_applies_the_ledger_before_records_are_searchable(self):
        executed = self.executed()
        restored = retention.restore_batch(self.store, self.records,
                                           batch_id=self.batch_id)
        self.assertTrue(restored["records_searchable"])
        withheld = {row["record_class"]: row
                    for row in restored["withheld_by_ledger"]}
        self.assertEqual(set(withheld),
                         set(retention.present_classes(self.store, self.batch)))
        self.assertEqual(restored["searchable"], [])
        self.assertEqual(withheld["EVIDENCE_ORIGINALS"]["disposition_id"],
                         executed["id"])
        self.assertTrue(withheld["EVIDENCE_ORIGINALS"]["certificate_id"]
                        .startswith("DSC-"))
        self.assertIn("RESTORE_APPLIED_LEDGER",
                      self.audit_actions(restored["restore_id"]))
        retrieval = retention.retrieve_records(self.store, self.records,
                                               batch_id=self.batch_id)
        self.assertTrue(retrieval["records"]["EVIDENCE_ORIGINALS"]
                        ["withheld_by_ledger"])
        self.assertTrue(retrieval["records"]["CASE_RECORD"]["withheld_by_ledger"])
        self.assertEqual(retrieval["disposition"]["withheld_classes"],
                         sorted(withheld))
        self.assertEqual(retrieval["disposition"]["searchable_classes"], [])
        self.assertEqual(retrieval["disposition"]["restored_at"],
                         restored["ledger_applied_at"])

    def test_restore_before_any_disposition_withholds_nothing(self):
        self.schedule_all(minimum_days=30)
        restored = retention.restore_batch(self.store, self.records,
                                           batch_id=self.batch_id)
        self.assertEqual(restored["withheld_by_ledger"], [])
        self.assertEqual(set(restored["searchable"]),
                         set(retention.present_classes(self.store, self.batch)))


class TestHoldCoverage(LifecycleFixture):
    def test_a_hold_covers_more_than_the_named_class(self):
        self.schedule_all(minimum_days=30)
        self.preservation_hold(self.records)
        state = self.obligations()
        hold = state["preservation_holds"][0]
        self.assertEqual(hold["covers"], list(retention.HOLD_COVERAGE))
        self.assertIn("verification_evidence", hold["covers"])
        self.assertIn("backups", hold["covers"])
        self.assertEqual(state["hold_coverage"]["applies_to"],
                         list(retention.HOLD_COVERAGE))
        self.build()  # a signed package is one of the things a hold covers
        retrieval = retention.retrieve_records(self.store, self.records,
                                               batch_id=self.batch_id)
        coverage = retrieval["hold_coverage"]
        self.assertEqual(coverage["originals"], 1)
        self.assertGreaterEqual(coverage["indexes"], 1)
        self.assertEqual(coverage["derivatives"], 0)
        self.assertEqual(coverage["backups"], 0)
        self.assertIn("backup expiry", coverage["note"])
