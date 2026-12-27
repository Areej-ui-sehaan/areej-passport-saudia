"""PR-19 escalation integrity (ADR 24): acknowledged notices are terminal
for attempts/ack/backup, failures never fabricate a backup, parties and
channels resolve, attempts cannot be future-dated, released holds spawn
no notices, and project-scoped holds queue follow-up. Pins: fail ->
delivered retry, reconcile/ack axis independence, e-mail never acks."""
from datetime import timedelta

from app import escalation, holds
from app.errors import ApiError
from app.seed import KABIR, MEERA, UTIL_ORG
from app.util import now_dt
from tests.test_iteration6_status_holds import StatusFixture, iso


class TestPr19Escalation(StatusFixture):
    def _notice(self, hold=None, **kw):
        hold = hold or self.hold(**kw)
        return hold, escalation.list_escalation_notices(
            self.store, self.preparer, hold["id"])[0]

    def _ack(self, nid, **kw):
        kw.setdefault("method", "phone")
        kw.setdefault("response_ref", "CALL-1 (fictional)")
        return escalation.acknowledge_escalation(self.store, self.officer, nid, **kw)

    # ------------------------------------------------------ terminal ack --
    def test_failed_attempt_after_acknowledgement_refused(self):
        _, n = self._notice()
        self._ack(n["id"])
        with self.assertRaises(ApiError) as ctx:
            escalation.record_escalation_attempt(
                self.store, self.officer, n["id"], channel="phone",
                outcome="failed", failure_reason="Line down (fictional)")
        self.assertEqual(ctx.exception.code, "NOTICE_ALREADY_ACKNOWLEDGED")
        after = escalation.get_escalation_notice(self.store, self.officer, n["id"])
        self.assertEqual(after["status"], "acknowledged")
        self.assertEqual(after["delivery_status"], "delivered")
        self.assertEqual(after["acknowledgement_status"], "acknowledged")

    def test_double_acknowledgement_refused_first_attribution_kept(self):
        _, n = self._notice()
        self._ack(n["id"], acknowledged_by_person=KABIR,
                  acknowledged_by_org=UTIL_ORG)
        with self.assertRaises(ApiError) as ctx:
            escalation.acknowledge_escalation(
                self.store, self.officer, n["id"], method="in_person",
                response_ref="CALL-2 (fictional)", acknowledged_by_person=MEERA,
                acknowledged_by_org=UTIL_ORG)
        self.assertEqual(ctx.exception.code, "NOTICE_ALREADY_ACKNOWLEDGED")
        after = escalation.get_escalation_notice(self.store, self.officer, n["id"])
        self.assertEqual(after["acknowledged_by_person"], KABIR)
        self.assertEqual(after["acknowledgement_ref"], "CALL-1 (fictional)")

    def test_assign_backup_after_acknowledgement_refused(self):
        _, n = self._notice()
        self._ack(n["id"])
        with self.assertRaises(ApiError) as ctx:
            escalation.assign_backup(self.store, self.officer, n["id"],
                                     backup_ref="Late backup (fictional)")
        self.assertEqual(ctx.exception.code, "NOTICE_ALREADY_ACKNOWLEDGED")

    # ------------------------------------------------------------- backup --
    def test_failure_without_named_backup_fabricates_nothing(self):
        _, n = self._notice()
        failed = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone", outcome="failed",
            failure_reason="No answer at primary (fictional)")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["backup_ref"], "")
        self.assertIsNone(failed["backup_person_id"])
        self.assertEqual(self.status()["status"], "HELD")  # case stays blocked
        assigned = escalation.assign_backup(
            self.store, self.officer, n["id"], backup_ref="Duty backup (fictional)",
            backup_person_id=KABIR, backup_org_id=UTIL_ORG)
        self.assertEqual(assigned["status"], "backup_assigned")
        self.assertEqual(assigned["backup_person_id"], KABIR)

    def test_failure_with_named_backup_assigns_it(self):
        _, n = self._notice(backup_ref="Duty backup (fictional)",
                            backup_person_id=KABIR, backup_org_id=UTIL_ORG)
        failed = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone", outcome="failed",
            failure_reason="No answer at primary (fictional)")
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["backup_person_id"], KABIR)

    # ------------------------------------------------------------ parties --
    def test_ghost_parties_refused(self):
        hold, n = self._notice()
        with self.assertRaises(ApiError) as ctx:
            escalation.create_escalation_notice(
                self.store, self.officer, hold["id"],
                recipient_person_id="PER-GHOST-DEMO", recipient_ref="X (fictional)")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")
        with self.assertRaises(ApiError) as ctx:
            escalation.assign_backup(self.store, self.officer, n["id"],
                                     backup_person_id=KABIR,
                                     backup_org_id="ORG-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "ORG_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            self._ack(n["id"], acknowledged_by_person="PER-GHOST-DEMO")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")

    # ------------------------------------------------------------ channels --
    def test_garbage_channel_refused_on_create_and_attempt(self):
        hold, n = self._notice()
        with self.assertRaises(ApiError) as ctx:
            escalation.create_escalation_notice(
                self.store, self.officer, hold["id"],
                recipient_ref="X (fictional)", channel="carrier_pigeon")
        self.assertEqual(ctx.exception.code, "CHANNEL_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            escalation.record_escalation_attempt(
                self.store, self.officer, n["id"], channel="smoke_signal",
                outcome="delivered", response_ref="S-1 (fictional)")
        self.assertEqual(ctx.exception.code, "CHANNEL_UNKNOWN")

    def test_email_acknowledgement_attempt_refused(self):
        _, n = self._notice()
        with self.assertRaises(ApiError) as ctx:
            escalation.record_escalation_attempt(
                self.store, self.officer, n["id"], channel="email",
                outcome="acknowledged", response_ref="MAIL-1 (fictional)")
        self.assertEqual(ctx.exception.code, "ACK_CHANNEL_NOT_DIRECT")
        # E-mail *delivery* is tracked but never acknowledges (legacy pin).
        after = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="email", outcome="delivered",
            response_ref="MAIL-2 (fictional)")
        self.assertEqual(after["acknowledgement_status"], "pending")

    def test_future_attempt_refused_past_attempt_allowed(self):
        _, n = self._notice()
        with self.assertRaises(ApiError) as ctx:
            escalation.record_escalation_attempt(
                self.store, self.officer, n["id"], channel="phone",
                outcome="dispatched",
                attempted_at=iso(now_dt() + timedelta(days=1)))
        self.assertEqual(ctx.exception.code, "ATTEMPT_IN_FUTURE")
        ok = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone",
            outcome="dispatched",
            attempted_at=iso(now_dt() - timedelta(minutes=5)))
        self.assertEqual(ok["dispatch_status"], "dispatched")

    # ------------------------------------------------------- hold lifecycle --
    def test_create_notice_on_released_hold_refused(self):
        hold, n = self._notice()
        holds.release_hold(self.store, self.officer, hold["id"],
                           release_kind="mistaken_concern",
                           reason="Wrong batch (fictional)",
                           basis_ref="Utility review UR-19 (fictional)")
        with self.assertRaises(ApiError) as ctx:
            escalation.create_escalation_notice(
                self.store, self.officer, hold["id"],
                recipient_ref="Duty phone (fictional)")
        self.assertEqual(ctx.exception.code, "HOLD_ALREADY_RELEASED")
        # Attempts against the already-queued notice remain factual records.
        after = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone", outcome="delivered",
            response_ref="CALL-LATE (fictional)")
        self.assertEqual(after["delivery_status"], "delivered")

    def test_create_notice_without_any_recipient_refused(self):
        hold, _ = self._notice()
        with self.store.tx() as conn:
            conn.execute("UPDATE holds SET contact_ref='' WHERE id=?", (hold["id"],))
        with self.assertRaises(ApiError) as ctx:
            escalation.create_escalation_notice(self.store, self.officer, hold["id"])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_project_scoped_hold_queues_direct_follow_up(self):
        hold = holds.record_hold(self.store, self.preparer, project_id=self.pid,
                                 scope_type="PROJECT",
                                 concern_text="project concern (fictional)")
        notices = escalation.list_escalation_notices(self.store, self.preparer,
                                                     hold["id"])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["status"], "queued")

    # ---------------------------------------------------------------- pins --
    def test_fail_then_delivered_retry_preserves_backup_and_history(self):
        _, n = self._notice(backup_ref="Duty backup (fictional)",
                            backup_person_id=KABIR, backup_org_id=UTIL_ORG)
        escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone", outcome="failed",
            failure_reason="No answer (fictional)")
        after = escalation.record_escalation_attempt(
            self.store, self.officer, n["id"], channel="phone", outcome="delivered",
            response_ref="CALL-9 (fictional)")
        self.assertEqual(after["status"], "delivered")
        self.assertEqual(after["backup_person_id"], KABIR)
        self.assertEqual([a["outcome"] for a in after["attempts"]],
                         ["failed", "delivered"])

    def test_reconcile_before_ack_axes_are_independent(self):
        _, n = self._notice()
        rec = escalation.reconcile_escalation(
            self.store, self.officer, n["id"],
            formal_notice_ref="FORMAL-19 (fictional)")
        self.assertEqual(rec["reconciliation_status"], "reconciled")
        self.assertEqual(rec["acknowledgement_status"], "pending")
        acked = self._ack(n["id"])
        self.assertEqual(acked["acknowledgement_status"], "acknowledged")
        self.assertEqual(acked["reconciliation_status"], "reconciled")
