"""PR-26 retention by record class and party (ADR 30, acceptance A09).

Acceptance: cancel a contract during an unresolved hold; required records
remain retrievable; one owner cannot lift another owner's hold.
"""
from app import retention
from app.errors import ApiError
from app.seed import FARAH, UTIL_ORG
from tests.support import actor
from tests.test_pr24_export import ExportFixture


class RetentionFixture(ExportFixture):
    def schedule(self, **kw):
        kw.setdefault("project_id", self.pid)
        kw.setdefault("record_class", "CASE_RECORD")
        kw.setdefault("party_org_id", "*")
        kw.setdefault("trigger_kind", "RECORDED")
        kw.setdefault("minimum_days", 0)
        kw.setdefault("instrument", "Pilot contract clause 7 (fictional)")
        kw.setdefault("basis_ref", "Pilot schedule basis (fictional)")
        return retention.define_schedule(self.store, self.records, **kw)

    def schedule_all(self, minimum_days=0):
        """Schedule every record class the batch actually holds."""
        classes = retention.present_classes(self.store, self.batch)
        out = []
        for record_class in classes:
            out.append(self.schedule(record_class=record_class,
                                     minimum_days=minimum_days))
        return out

    def preservation_hold(self, actor_obj=None, **kw):
        kw.setdefault("project_id", self.pid)
        kw.setdefault("scope_ref", self.batch["id"])
        kw.setdefault("record_class", "CASE_RECORD")
        kw.setdefault("reason", "Preservation requested (fictional)")
        return retention.place_preservation_hold(
            self.store, actor_obj or self.records, **kw)

    def obligations(self):
        return retention.obligations(self.store, self.records,
                                     batch_id=self.batch["id"])


class TestSchedules(RetentionFixture):
    def test_schedule_shape_is_validated(self):
        for bad in (True, 1.5, "abc", -1):
            with self.subTest(bad=bad):
                with self.assertRaises(ApiError):
                    self.schedule(minimum_days=bad)
        with self.assertRaises(ApiError) as ctx:
            self.schedule(record_class="NOT_A_CLASS")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            self.schedule(party_org_id="ORG-GHOST")
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            self.schedule(basis_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.schedule(trigger_kind="SOMETIME")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        ok = self.schedule(minimum_days="30", extension_days="5")
        self.assertEqual(ok["minimum_days"], 30)
        self.assertEqual(ok["extension_days"], 5)

    def test_identical_replay_is_idempotent_and_conflicts_refuse(self):
        first = self.schedule()
        again = self.schedule()
        self.assertTrue(again.get("duplicate"))
        self.assertEqual(again["id"], first["id"])
        with self.assertRaises(ApiError) as ctx:
            self.schedule(minimum_days=90)
        self.assertEqual(ctx.exception.code, "SCHEDULE_CONFLICT")

    def test_obligations_resolve_by_record_class_and_party(self):
        self.schedule(minimum_days=30)
        self.schedule(record_class="EVIDENCE_ORIGINALS", minimum_days=365,
                      basis_ref="Evidence duty (fictional)")
        state = self.obligations()
        classes = {(o["record_class"], o["party_org_id"])
                   for o in state["obligations"]}
        self.assertIn(("CASE_RECORD", "*"), classes)
        self.assertIn(("EVIDENCE_ORIGINALS", "*"), classes)
        for row in state["obligations"]:
            self.assertTrue(row["due_at"])
        self.assertFalse(state["disposition_allowed"])


class TestPreservationHolds(RetentionFixture):
    def test_one_owner_cannot_lift_another_owners_hold(self):
        self.schedule()
        hold = self.preservation_hold(self.records)  # utility records officer
        self.assertEqual(hold["owner_org_id"], UTIL_ORG)
        with self.assertRaises(ApiError) as ctx:
            retention.release_preservation_hold(
                self.store, self.admin, hold["id"], reason="Contractor release")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "FOREIGN_RETENTION_HOLD")
        released = retention.release_preservation_hold(
            self.store, self.records, hold["id"], reason="Owner release")
        self.assertEqual(released["status"], "released")
        with self.assertRaises(ApiError) as ctx:
            retention.release_preservation_hold(
                self.store, self.records, hold["id"], reason="Again")
        self.assertEqual(ctx.exception.code, "RETENTION_HOLD_ALREADY_RELEASED")

    def test_release_one_of_two_holds_and_the_other_still_binds(self):
        self.schedule()
        utility_hold = self.preservation_hold(self.records)
        contractor_hold = self.preservation_hold(
            self.admin, reason="Contractor preservation (fictional)")
        self.assertNotEqual(utility_hold["owner_org_id"],
                            contractor_hold["owner_org_id"])
        retention.release_preservation_hold(
            self.store, self.records, utility_hold["id"], reason="Utility release")
        state = self.obligations()
        self.assertTrue(state["preservation_holds"])
        self.assertEqual(state["preservation_holds"][0]["id"],
                         contractor_hold["id"])
        self.assertTrue(state["blockers"])
        self.assertFalse(state["disposition_allowed"])

    def test_hold_on_unknown_scope_is_concealed(self):
        with self.assertRaises(ApiError) as ctx:
            self.preservation_hold(scope_ref="BAT-GHOST")
        self.assertEqual(ctx.exception.status, 404)


class TestDisposition(RetentionFixture):
    def test_cancellation_during_hold_retains_and_records_stay_retrievable(self):
        self.schedule_all(minimum_days=30)
        self.preservation_hold(self.records)
        result = retention.request_disposition(
            self.store, self.records, batch_id=self.batch["id"],
            request_kind="CONTRACT_CANCELLATION",
            reason="Contract cancelled during a stop (fictional)")
        self.assertEqual(result["outcome"], "RETAINED")
        self.assertTrue(result["blockers"])
        self.assertTrue(result["records_retrievable"])
        self.assertTrue(all(row["action"] == "RETENTION_HELD"
                            for row in result["log"]))
        retrieval = retention.retrieve_records(
            self.store, self.records, batch_id=self.batch["id"])
        self.assertTrue(retrieval["retrievable"])
        self.assertEqual(retrieval["records"]["EVIDENCE_ORIGINALS"]
                         ["original_bytes_retained"], 1)
        self.assertGreaterEqual(retrieval["records"]["CASE_RECORD"]["revisions"], 1)
        self.assertGreater(retrieval["audit_events"], 0)
        # History was not deleted by the cancellation request.
        self.assertTrue(self.store.q1(
            "SELECT id FROM evidence_files WHERE id=?", (self.evidence["id"],)))

    def test_authorised_disposition_when_obligations_have_run(self):
        self.schedule_all(minimum_days=0)
        state = self.obligations()
        self.assertTrue(all(row["status"] == "OVERDUE"
                            for row in state["obligations"]), state)
        self.assertTrue(state["disposition_allowed"])
        result = retention.request_disposition(
            self.store, self.records, batch_id=self.batch["id"],
            request_kind="RETIREMENT", reason="Retention period complete (fictional)")
        self.assertEqual(result["outcome"], "AUTHORISED")
        self.assertEqual({row["action"] for row in result["log"]},
                         {"DISPOSITION_AUTHORISED"})
        logged = retention.list_dispositions(self.store, self.records,
                                             batch_id=self.batch["id"])
        self.assertEqual(logged[0]["outcome"], "AUTHORISED")

    def test_disposition_requires_reason_and_known_request_kind(self):
        self.schedule()
        with self.assertRaises(ApiError) as ctx:
            retention.request_disposition(self.store, self.records,
                                          batch_id=self.batch["id"], reason="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            retention.request_disposition(
                self.store, self.records, batch_id=self.batch["id"],
                request_kind="SHRED", reason="x")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            retention.request_disposition(self.store, self.records,
                                          batch_id="BAT-GHOST", reason="x")
        self.assertEqual(ctx.exception.status, 404)

    def test_retention_administration_requires_mfa(self):
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            retention.define_schedule(
                self.store, weak, project_id=self.pid, record_class="CASE_RECORD",
                minimum_days=30, basis_ref="Basis (fictional)")
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
