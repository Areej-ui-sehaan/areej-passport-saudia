"""PR-30 recovery HTTP contract (PRD 11).

The operator surface during a recovery: issue and inspect independent receipts,
reconcile the restored copy against the journal, and reopen reliance only when
the reconciliation stands.  A blocked copy must refuse new reliance over HTTP
with 423, not quietly serve it.
"""
from __future__ import annotations

import os
import tempfile
import unittest

from app import evidence, holds, receipts
from app.seed import FARAH
from tests.support import actor
from tests.test_http_pr24 import Pr24HttpFixture


class Pr30HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.journal = os.path.join(self.tmp.name, "receipts.jsonl")
        self._env_was = os.environ.get(receipts.JOURNAL_ENV)
        os.environ[receipts.JOURNAL_ENV] = self.journal
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]
        self.fixture_actor = actor(self.store, FARAH)
        self.evidence = evidence.record_evidence_file(
            self.store, self.fixture_actor, issuer="LabCo (fictional)",
            report_id="RPT-30-HTTP", issue_time="2026-12-01T10:00:00+05:30",
            result_text="pH 7.0", raw_content=b"pr-30 http lab bytes",
            media_type="application/pdf")
        self.stop = holds.record_hold(
            self.store, self.fixture_actor, batch_id=self.batch_id,
            concern_text="Stop for the HTTP drill (fictional)")

    def tearDown(self):
        if self._env_was is None:
            os.environ.pop(receipts.JOURNAL_ENV, None)
        else:
            os.environ[receipts.JOURNAL_ENV] = self._env_was
        self.tmp.cleanup()
        super().tearDown()

    def backfill(self):
        return self.call("POST", "/v1/recovery/receipts/backfill", {},
                         token=self.records_tok)

    def reconcile(self, **body):
        body.setdefault("restored_copy_ref", "RESTORE-30-HTTP (fictional)")
        return self.call("POST", "/v1/recovery/runs", body, token=self.records_tok)


class TestReceiptsOverHttp(Pr30HttpFixture):
    def test_issue_list_and_verify_the_journal(self):
        status, receipt = self.call(
            "POST", "/v1/recovery/receipts",
            {"kind": "COMMIT_BOUNDARY", "subject_id": "HEAD-00000001",
             "subject_digest": "1", "detail": {"note": "checkpoint"}},
            token=self.records_tok)
        self.assertEqual(status, 201, receipt)
        self.assertEqual(receipt["kind"], "COMMIT_BOUNDARY")
        self.assertTrue(receipt["receipt_digest"])
        self.assertEqual(receipt["journal_ref"], self.journal)
        status, listed = self.call("GET", "/v1/recovery/receipts",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["receipt_ref"], receipt["receipt_ref"])
        status, journal = self.call("GET", "/v1/recovery/journal",
                                    token=self.records_tok)
        self.assertEqual(status, 200, journal)
        self.assertTrue(journal["chain_ok"])
        self.assertEqual(journal["count"], 1)
        self.assertEqual(journal["latest_digest"], receipt["receipt_digest"])

    def test_backfill_receipts_evidence_and_stops(self):
        status, out = self.backfill()
        self.assertEqual(status, 200, out)
        self.assertEqual(out["issued"]["evidence"], 1)
        self.assertGreaterEqual(out["issued"]["stops"], 1)
        self.assertEqual(out["receipted_head_seq"],
                         self.store.q1("SELECT COALESCE(MAX(seq),0) AS n "
                                       "FROM audit_events")["n"])
        again = self.backfill()
        self.assertEqual(again[1]["issued"]["evidence"], 0)

    def test_receipt_refusals_are_explicit(self):
        status, body = self.call(
            "POST", "/v1/recovery/receipts",
            {"kind": "SOMETHING", "subject_id": "X"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "RECEIPT_KIND_UNKNOWN")
        status, body = self.call(
            "POST", "/v1/recovery/receipts",
            {"kind": "EVIDENCE_ACKNOWLEDGED", "subject_id": ""},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        weak = self.dev_token(FARAH, "ORG-EPC-DEMO", mfa=False)
        status, body = self.call(
            "POST", "/v1/recovery/receipts",
            {"kind": "COMMIT_BOUNDARY", "subject_id": "HEAD-1"}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")


class TestReconciliationOverHttp(Pr30HttpFixture):
    def test_reconcile_then_reopen_reliance(self):
        self.backfill()
        status, report = self.reconcile()
        self.assertEqual(status, 201, report)
        self.assertEqual(report["verdict"], "RECONCILED", report["blocking_reasons"])
        self.assertTrue(report["reliance_blocked"])
        self.assertTrue(report["reopen_allowed"])
        status, gate = self.call("GET", "/v1/recovery/status", token=self.records_tok)
        self.assertEqual(status, 200, gate)
        self.assertTrue(gate["reliance_blocked"])
        self.assertEqual(gate["blocking_reasons"], ["RECOVERY_NOT_REOPENED"])
        status, body = self.call(
            "POST", f"/v1/recovery/runs/{report['run_id']}/reopen",
            {"note": "Journal reconciled (fictional)"}, token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["reliance_blocked"])
        self.assertTrue(body["reopened_at"])
        status, gate = self.call("GET", "/v1/recovery/status", token=self.records_tok)
        self.assertFalse(gate["reliance_blocked"])
        self.assertEqual(gate["blocking_reasons"], [])
        status, body = self.call(
            "POST", f"/v1/recovery/runs/{report['run_id']}/reopen", {},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ALREADY_REOPENED")

    def test_a_missing_stop_blocks_reliance_over_http(self):
        self.backfill()
        with self.store.tx() as conn:
            conn.execute("DELETE FROM hold_field_confirmations WHERE hold_id=?",
                         (self.stop["id"],))
            conn.execute("UPDATE escalation_notices SET hold_id=NULL WHERE hold_id=?",
                         (self.stop["id"],))
            conn.execute("DELETE FROM holds WHERE id=?", (self.stop["id"],))
        status, report = self.reconcile()
        self.assertEqual(status, 201, report)
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        status, body = self.call(
            "POST", f"/v1/recovery/runs/{report['run_id']}/reopen", {},
            token=self.records_tok)
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "RECOVERY_NOT_RECONCILED")
        self.assertEqual(body["missing_stops"], [self.stop["id"]])
        status, gate = self.call("GET", "/v1/recovery/status", token=self.records_tok)
        self.assertEqual(status, 200, gate)
        self.assertTrue(gate["reliance_blocked"])
        self.assertEqual(gate["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        # Nothing that would create new reliance gets through.
        status, body = self.call(
            "POST", "/v1/batches",
            {"project_id": self.pid, "opening_litres_raw": "1 kL",
             "opening_state": "measured"}, token=self.admin_tok)
        self.assertEqual(status, 423, body)
        self.assertEqual(body["code"], "RELIANCE_BLOCKED")
        self.assertEqual(body["blocking_reasons"], ["COMMITTED_STOP_MISSING"])
        # Reads still work, and the recovery surface stays reachable.
        status, snapshot = self.call("GET", "/v1/recovery/snapshot",
                                     token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertNotIn(self.stop["id"], snapshot["stops"])
        self.assertGreaterEqual(snapshot["evidence_count"], 1)
        self.assertGreater(snapshot["head_seq"], 0)
        status, receipts_list = self.call("GET", "/v1/recovery/receipts",
                                          token=self.records_tok)
        self.assertEqual(status, 200, receipts_list)
        self.assertGreaterEqual(len(receipts_list["items"]), 2)

    def test_runs_are_listed_and_readable(self):
        self.backfill()
        status, report = self.reconcile()
        self.assertEqual(status, 201, report)
        status, listed = self.call("GET", "/v1/recovery/runs", token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["run_id"], report["run_id"])
        self.assertEqual(listed["items"][0]["verdict"], "RECONCILED")
        status, fetched = self.call(
            "GET", f"/v1/recovery/runs/{report['run_id']}", token=self.records_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["heads"], report["heads"])
        self.assertEqual(fetched["targets"]["rto_hours"], 4)
        self.assertEqual(fetched["targets"]["max_loss_minutes"], 5)

    def test_reconciliation_needs_a_named_copy(self):
        status, body = self.call("POST", "/v1/recovery/runs",
                                 {"restored_copy_ref": ""}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")


if __name__ == "__main__":
    unittest.main()
