"""PR-30 recovery (ADR 40, PRD 11).

The acceptance test is: restore an isolated copy, compare the sequence heads and
the object inventory with the independent receipts, and make a missing
committed stop prevent reopening.  These tests pin the comparisons, the
refusals, the targets (four hours, five minutes) and the reliance gate.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import cases, evidence, holds, receipts, recovery
from app.errors import ApiError
from app.seed import FARAH
from tests.support import actor, project_id, seeded_store


class RecoveryFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]
        self.tmp = tempfile.TemporaryDirectory()
        self.journal = os.path.join(self.tmp.name, "receipts.jsonl")
        self.evidence = evidence.record_evidence_file(
            self.store, self.admin, issuer="LabCo (fictional)",
            report_id="RPT-30", issue_time="2026-12-01T10:00:00+05:30",
            result_text="pH 7.1", raw_content=b"pr-30 original lab bytes",
            media_type="application/pdf")
        self.stop = holds.record_hold(
            self.store, self.admin, batch_id=self.batch_id,
            concern_text="Discharge continues; stop work (fictional)")

    def tearDown(self):
        self.tmp.cleanup()

    def receipt_everything(self):
        return receipts.backfill(self.store, self.admin, journal=self.journal)

    def reconcile(self, **kw):
        kw.setdefault("restored_copy_ref", "RESTORE-30-A (fictional copy)")
        kw.setdefault("journal", self.journal)
        return recovery.reconcile(self.store, self.admin, **kw)

    def break_evidence_digest(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE evidence_files SET raw_digest=? WHERE id=?",
                         ("0" * 64, self.evidence["id"]))

    def age_head(self, seconds):
        """Make the copy look restored from ``seconds`` before its last commit."""
        head = self.store.q1("SELECT MAX(seq) AS n FROM audit_events")["n"]
        row = self.store.q1("SELECT recorded_at FROM audit_events WHERE seq=?",
                            (head,))
        from app.util import now_dt
        from datetime import timedelta
        older = (now_dt() - timedelta(seconds=seconds)).isoformat().replace(
            "+00:00", "Z")
        self.assertLess(older, row["recorded_at"])
        with self.store.tx() as conn:
            conn.execute("UPDATE audit_events SET recorded_at=? WHERE seq=?",
                         (older, head))
        return older


class TestIndependentReceipts(RecoveryFixture):
    def test_a_receipt_lands_in_the_journal_and_the_mirror(self):
        receipt = receipts.acknowledge_evidence(self.store, self.admin,
                                               self.evidence["id"],
                                               journal=self.journal)
        self.assertEqual(receipt["kind"], receipts.EVIDENCE_ACKNOWLEDGED)
        self.assertEqual(receipt["subject_id"], self.evidence["id"])
        self.assertEqual(receipt["object_digest"], self.evidence["raw_digest"])
        self.assertEqual(receipt["object_bytes"],
                         self.evidence["file_length"])
        doc = receipts.read_journal(self.journal)
        self.assertEqual(doc["count"], 1)
        self.assertTrue(doc["chain_ok"])
        self.assertEqual(doc["latest_digest"], receipt["receipt_digest"])
        mirror = receipts.list_receipts(self.store, self.admin)
        self.assertEqual(mirror[0]["receipt_ref"], receipt["receipt_ref"])
        self.assertEqual(mirror[0]["journal_ref"], self.journal)
        events = [r["action"] for r in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type='evidence_receipt'")]
        self.assertIn("INDEPENDENT_RECEIPT_ISSUED", events)

    def test_the_journal_chains_each_receipt_to_the_last(self):
        first = receipts.acknowledge_evidence(self.store, self.admin,
                                              self.evidence["id"],
                                              journal=self.journal)
        second = receipts.commit_stop(self.store, self.admin, self.stop["id"],
                                      journal=self.journal)
        third = receipts.commit_boundary(self.store, self.admin,
                                         journal=self.journal)
        doc = receipts.read_journal(self.journal)
        self.assertEqual(doc["count"], 3)
        self.assertTrue(doc["chain_ok"])
        chain = [(r["receipt_ref"], r["previous_receipt_digest"])
                 for r in doc["receipts"]]
        self.assertEqual(chain[0][1], "GENESIS")
        self.assertEqual(chain[1][1], first["receipt_digest"])
        self.assertEqual(chain[2][1], second["receipt_digest"])
        self.assertEqual(doc["receipts"][2]["receipt_digest"],
                         third["receipt_digest"])
        self.assertEqual(doc["receipts"][2]["kind"], receipts.COMMIT_BOUNDARY)

    def test_a_tampered_journal_is_detected(self):
        receipts.commit_boundary(self.store, self.admin, journal=self.journal)
        receipts.commit_boundary(self.store, self.admin, journal=self.journal)
        with open(self.journal, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
        body = json.loads(lines[0])
        body["object_digest"] = "tampered"
        lines[0] = json.dumps(body, sort_keys=True) + "\n"
        with open(self.journal, "w", encoding="utf-8") as handle:
            handle.writelines(lines)
        doc = receipts.read_journal(self.journal)
        self.assertFalse(doc["chain_ok"])
        self.assertEqual(doc["broken_at"]["reason"], "CHAIN_BROKEN")
        self.assertEqual(doc["broken_at"]["index"], 0)

    def test_receipt_basis_and_kind_are_closed(self):
        with self.assertRaises(ApiError) as ctx:
            receipts.issue(self.store, self.admin, kind="MAYBE",
                           subject_id="X", journal=self.journal)
        self.assertEqual(ctx.exception.code, "RECEIPT_KIND_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            receipts.issue(self.store, self.admin,
                           kind=receipts.COMMIT_BOUNDARY, subject_id="",
                           journal=self.journal)
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            receipts.issue(self.store, self.admin, kind=receipts.EVIDENCE_ACKNOWLEDGED,
                           subject_id="EVD-X", object_bytes=-1,
                           journal=self.journal)
        self.assertEqual(ctx.exception.code, "INVALID_OBJECT_SIZE")
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            receipts.commit_boundary(self.store, weak, journal=self.journal)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")

    def test_only_a_committed_stop_is_receipted(self):
        holds.release_hold(self.store, self.admin, self.stop["id"],
                           release_kind="mistaken_concern",
                           reason="Released for the drill (fictional)",
                           basis_ref="Utility review U-30 (fictional)")
        with self.assertRaises(ApiError) as ctx:
            receipts.commit_stop(self.store, self.admin, self.stop["id"],
                                 journal=self.journal)
        self.assertEqual(ctx.exception.code, "STOP_NOT_COMMITTED")

    def test_acknowledgement_is_idempotent_and_backfill_tops_up(self):
        first = receipts.acknowledge_evidence(self.store, self.admin,
                                              self.evidence["id"],
                                              journal=self.journal)
        again = receipts.acknowledge_evidence(self.store, self.admin,
                                              self.evidence["id"],
                                              journal=self.journal)
        self.assertEqual(first["receipt_ref"], again["receipt_ref"])
        self.assertEqual(receipts.read_journal(self.journal)["count"], 1)
        out = self.receipt_everything()
        self.assertEqual(out["issued"]["evidence"], 0)      # already receipted
        self.assertGreaterEqual(out["issued"]["stops"], 1)
        self.assertEqual(out["issued"]["boundary"], 1)
        self.assertEqual(out["journal_ref"], self.journal)
        self.assertEqual(receipts.read_journal(self.journal)["count"],
                         1 + out["issued"]["stops"] + 1)


class TestReconciliation(RecoveryFixture):
    def test_a_matching_copy_reconciles_and_wants_reopening(self):
        self.receipt_everything()
        report = self.reconcile()
        self.assertEqual(report["verdict"], "RECONCILED")
        self.assertEqual(report["blocking_reasons"], [])
        self.assertTrue(report["reopen_allowed"])
        self.assertTrue(report["reliance_blocked"])
        self.assertEqual(report["heads"]["head_gap"], 0)
        self.assertEqual(report["heads"]["lost_commits"], 0)
        self.assertEqual(report["objects"]["missing"], [])
        self.assertEqual(report["stops"]["missing"], [])
        self.assertEqual(report["loss"]["within_target"], True)
        self.assertEqual(report["recovery"]["within_target"], True)
        self.assertTrue(report["receipts"]["chain_ok"])
        self.assertEqual(report["targets"], {"rto_hours": 4,
                                             "max_loss_minutes": 5,
                                             "missing_stop_blocks_reopening": True})
        self.assertEqual(report["next_actions"], ["REOPEN_RELIANCE"])

    def test_a_missing_committed_stop_blocks_and_prevents_reopening(self):
        self.receipt_everything()
        with self.store.tx() as conn:
            conn.execute("DELETE FROM hold_field_confirmations WHERE hold_id=?",
                         (self.stop["id"],))
            conn.execute("UPDATE escalation_notices SET hold_id=NULL "
                         "WHERE hold_id=?", (self.stop["id"],))
            conn.execute("DELETE FROM holds WHERE id=?", (self.stop["id"],))
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        self.assertEqual(report["stops"]["missing"], [self.stop["id"]])
        self.assertFalse(report["reopen_allowed"])
        self.assertEqual(report["next_actions"], ["RESTORE_MISSING_FACTS"])
        with self.assertRaises(ApiError) as ctx:
            recovery.reopen(self.store, self.admin, report["run_id"])
        self.assertEqual(ctx.exception.code, "RECOVERY_NOT_RECONCILED")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.extra["missing_stops"], [self.stop["id"]])
        self.assertIn("COMMITTED_STOP_MISSING",
                      ctx.exception.extra["blocking_reasons"])

    def test_acknowledged_evidence_missing_from_the_copy_blocks(self):
        self.receipt_everything()
        with self.store.tx() as conn:
            conn.execute("DELETE FROM evidence_attestations WHERE evidence_id=?",
                         (self.evidence["id"],))
            conn.execute("DELETE FROM evidence_files WHERE id=?",
                         (self.evidence["id"],))
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"],
                         ["ACKNOWLEDGED_EVIDENCE_MISSING"])
        self.assertEqual(report["objects"]["missing"], [self.evidence["id"]])
        self.assertFalse(report["reopen_allowed"])

    def test_a_changed_object_digest_blocks(self):
        self.receipt_everything()
        self.break_evidence_digest()
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["EVIDENCE_DIGEST_MISMATCH"])
        self.assertEqual(report["objects"]["digest_mismatches"],
                         [self.evidence["id"]])
        self.assertEqual(report["objects"]["missing"], [])

    def test_an_unreceipted_object_is_recorded_not_fatal(self):
        self.receipt_everything()
        extra = evidence.record_evidence_file(
            self.store, self.admin, issuer="LabCo (fictional)",
            report_id="RPT-30-B", issue_time="2026-12-02T10:00:00+05:30",
            result_text="pH 7.0", raw_content=b"later bytes",
            media_type="application/pdf")
        report = self.reconcile()
        self.assertEqual(report["verdict"], "RECONCILED")
        self.assertEqual(report["objects"]["unreceipted"], [extra["id"]])

    def test_no_receipts_cannot_reconcile_anything(self):
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["NO_INDEPENDENT_RECEIPTS"])
        self.assertEqual(report["receipts"]["seen"], 0)

    def test_the_loss_window_target_is_enforced(self):
        self.receipt_everything()
        head = self.store.q1("SELECT MAX(seq) AS n FROM audit_events")["n"]
        with self.store.tx() as conn:
            conn.execute("DELETE FROM audit_events WHERE seq > ?", (head - 3,))
        self.age_head(600)                     # copy is ten minutes behind
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertIn("LOSS_WINDOW_EXCEEDED", report["blocking_reasons"])
        self.assertGreater(report["loss"]["seconds"], 500)
        self.assertFalse(report["loss"]["within_target"])
        self.assertGreater(report["heads"]["lost_commits"], 0)

    def test_the_four_hour_recovery_target_is_enforced(self):
        self.receipt_everything()
        report = self.reconcile(incident_at="2026-12-27T00:00:00Z")
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["RECOVERY_TIME_EXCEEDED"])
        self.assertFalse(report["recovery"]["within_target"])
        self.assertGreater(report["recovery"]["hours"], 4)

    def test_a_broken_journal_blocks_reconciliation(self):
        self.receipt_everything()
        with open(self.journal, "a", encoding="utf-8") as handle:
            handle.write('{"receipt_ref":"RCP-FAKE"}\n')
        doc = receipts.read_journal(self.journal)
        self.assertFalse(doc["chain_ok"])
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertIn("RECEIPT_CHAIN_BROKEN", report["blocking_reasons"])

    def test_reconciliation_needs_a_named_copy_and_mfa(self):
        with self.assertRaises(ApiError) as ctx:
            recovery.reconcile(self.store, self.admin, restored_copy_ref="",
                               journal=self.journal)
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            recovery.reconcile(self.store, weak, restored_copy_ref="COPY",
                               journal=self.journal)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")


class TestRelianceGate(RecoveryFixture):
    def test_a_blocked_copy_cannot_take_new_reliance(self):
        self.receipt_everything()
        with self.store.tx() as conn:
            conn.execute("DELETE FROM hold_field_confirmations WHERE hold_id=?",
                         (self.stop["id"],))
            conn.execute("UPDATE escalation_notices SET hold_id=NULL "
                         "WHERE hold_id=?", (self.stop["id"],))
            conn.execute("DELETE FROM holds WHERE id=?", (self.stop["id"],))
        report = self.reconcile()
        self.assertEqual(report["verdict"], "BLOCKED")
        with self.assertRaises(ApiError) as ctx:
            cases.create_batch(self.store, self.admin, project_id=self.pid,
                               opening_litres_raw="1 kL",
                               opening_state="measured")
        self.assertEqual(ctx.exception.status, 423)
        self.assertEqual(ctx.exception.code, "RELIANCE_BLOCKED")
        self.assertEqual(ctx.exception.extra["blocking_reasons"],
                         ["COMMITTED_STOP_MISSING"])
        status = recovery.status(self.store, self.admin)
        self.assertTrue(status["reliance_blocked"])
        self.assertEqual(status["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        self.assertEqual(status["next_actions"],
                         ["COMPLETE_RECOVERY_RECONCILIATION"])
        # Reads are not reliance: inspecting the copy still works.
        self.assertTrue(self.store.q1("SELECT id FROM batches WHERE id=?",
                                      (self.batch_id,)))
        # The recovery actions themselves stay reachable.
        receipts.commit_boundary(self.store, self.admin, journal=self.journal)

    def test_reconciled_but_unreopened_still_blocks(self):
        self.receipt_everything()
        report = self.reconcile()
        self.assertEqual(report["verdict"], "RECONCILED")
        status = recovery.status(self.store, self.admin)
        self.assertTrue(status["reliance_blocked"])
        self.assertEqual(status["blocking_reasons"], ["RECOVERY_NOT_REOPENED"])
        with self.assertRaises(ApiError) as ctx:
            cases.create_batch(self.store, self.admin, project_id=self.pid,
                               opening_litres_raw="1 kL", opening_state="measured")
        self.assertEqual(ctx.exception.code, "RELIANCE_BLOCKED")
        reopened = recovery.reopen(self.store, self.admin, report["run_id"],
                                   note="Reconciled against the journal (fictional)")
        self.assertFalse(reopened["reliance_blocked"])
        self.assertTrue(reopened["reopened_at"])
        self.assertEqual(reopened["reopen_note"],
                         "Reconciled against the journal (fictional)")
        status = recovery.status(self.store, self.admin)
        self.assertFalse(status["reliance_blocked"])
        self.assertEqual(status["blocking_reasons"], [])
        batch = cases.create_batch(self.store, self.admin, project_id=self.pid,
                                   opening_litres_raw="1 kL",
                                   opening_state="measured")
        self.assertTrue(batch["id"])
        with self.assertRaises(ApiError) as ctx:
            recovery.reopen(self.store, self.admin, report["run_id"])
        self.assertEqual(ctx.exception.code, "ALREADY_REOPENED")
        events = [r["action"] for r in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type='recovery_run'")]
        self.assertIn("RECOVERY_REOPENED", events)


class TestRestoreDrill(RecoveryFixture):
    def test_an_isolated_copy_is_restored_and_compared(self):
        isolate = os.path.join(self.tmp.name, "isolated", "copy.db")
        report = recovery.drill(self.store, self.admin, journal=self.journal,
                                isolate_path=isolate)
        self.assertTrue(os.path.exists(isolate))
        self.assertEqual(report["verdict"], "RECONCILED", report["blocking_reasons"])
        self.assertEqual(report["drill"]["isolate_path"], os.path.abspath(isolate))
        self.assertEqual(report["drill"]["source_head_seq"],
                         report["heads"]["restored_head_seq"])
        self.assertGreaterEqual(report["receipts"]["seen"], 2)
        self.assertEqual(report["stops"]["missing"], [])
        self.assertEqual(report["objects"]["missing"], [])
        self.assertEqual(report["drill"]["simulated_loss"], {})

    def test_a_simulated_lost_stop_prevents_reopening(self):
        isolate = os.path.join(self.tmp.name, "isolated", "lost-stop.db")
        report = recovery.drill(self.store, self.admin, journal=self.journal,
                                isolate_path=isolate, drop_stops=1)
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        self.assertTrue(report["drill"]["simulated_loss"]["dropped_stops"])
        self.assertFalse(report["reopen_allowed"])

    def test_the_cli_reports_the_drill(self):
        db = os.path.join(self.tmp.name, "cli-primary.db")
        from app.db import Store
        from app.seed import seed_demo
        store = Store(db)
        seed_demo(store)
        isolate = os.path.join(self.tmp.name, "cli-copy.db")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = recovery.main(["drill", "--db", db, "--journal", self.journal,
                                  "--isolate", isolate, "--json-out",
                                  os.path.join(self.tmp.name, "report.json")])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["verdict"], "RECONCILED")
        with open(os.path.join(self.tmp.name, "report.json"), encoding="utf-8") as h:
            self.assertEqual(json.load(h)["run_id"], report["run_id"])


if __name__ == "__main__":
    unittest.main()
