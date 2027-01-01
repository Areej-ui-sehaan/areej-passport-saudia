"""PR-13 submission audit tests (ADR 18): sealed-packet fidelity, seal
retry coherence, manifest assertion binding, terminal receipts with
recorder identity, ordering and timestamp validation, concurrent seal."""
import threading
import unittest

from app import cases, projects, submissions
from app.seed import ASHA, FARAH, MEERA, ROHAN, EPC_ORG, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests import clock

DEST = "Utility review desk (fictional)"


class Pr13Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.officer = actor(self.store, MEERA)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")

    def _seal(self, **kw):
        kw.setdefault("destination", DEST)
        return submissions.seal_revision(self.store, self.preparer,
                                         revision_id=self.rev, **kw)

    def _dispatched(self):
        sub = self._seal()
        return submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                           dispatch_ref="DSP-1 (fictional)")


class TestSealCoherence(Pr13Fixture):
    def test_lost_response_retry_same_params_one_revision(self):
        first = self._seal(declared_omissions=[
            {"item": "lab evidence", "reason": "pending (fictional)"}])
        again = self._seal(declared_omissions=[
            {"item": "lab evidence", "reason": "pending (fictional)"}])
        self.assertTrue(again["duplicate"])
        self.assertEqual(first["id"], again["id"])
        n = self.store.q1("SELECT COUNT(*) AS n FROM submissions WHERE revision_id=?",
                          (self.rev,))["n"]
        self.assertEqual(n, 1)

    def test_retry_with_different_destination_refused(self):
        self._seal()
        with self.assertRaises(ApiError) as ctx:
            self._seal(destination="Somewhere else (fictional)")
        self.assertEqual(ctx.exception.code, "SUBMISSION_ALREADY_SEALED")

    def test_retry_with_different_omissions_refused(self):
        self._seal()
        with self.assertRaises(ApiError) as ctx:
            self._seal(declared_omissions=[
                {"item": "lab evidence", "reason": "pending (fictional)"}])
        self.assertEqual(ctx.exception.code, "SUBMISSION_ALREADY_SEALED")

    def test_destination_required_and_omissions_validated(self):
        with self.assertRaises(ApiError) as ctx:
            submissions.seal_revision(self.store, self.preparer,
                                      revision_id=self.rev)
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertEqual(ctx.exception.extra["missing_field"], "destination")
        for junk in (["junk"], [{"item": "x"}], [{"reason": "y"}],
                     [{"item": " ", "reason": "y"}]):
            with self.subTest(junk=junk):
                with self.assertRaises(ApiError) as ctx:
                    self._seal(declared_omissions=junk)
                self.assertEqual(ctx.exception.code, "DECLARED_OMISSIONS_INVALID")

    def test_concurrent_seal_collapses_to_one(self):
        barrier = threading.Barrier(4)
        results, errors = [], []

        def worker():
            try:
                barrier.wait(timeout=10)
                results.append(self._seal())
            except Exception as exc:  # collected for assertion below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        self.assertEqual(sum(1 for r in results if not r["duplicate"]), 1)
        self.assertEqual(len({r["id"] for r in results}), 1)
        n = self.store.q1("SELECT COUNT(*) AS n FROM submissions WHERE revision_id=?",
                          (self.rev,))["n"]
        self.assertEqual(n, 1)


class TestSealedPacketFidelity(Pr13Fixture):
    def test_packet_after_seal_is_the_stored_packet(self):
        sealed = self._seal()
        runs_before = self.store.q1(
            "SELECT COUNT(*) AS n FROM check_runs WHERE revision_id=?",
            (self.rev,))["n"]
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster CHANGED (fictional)"})
        packet = submissions.build_packet(self.store, self.preparer, self.rev,
                                          destination="Ignored (fictional)")
        self.assertTrue(packet["sealed"])
        self.assertEqual(packet["manifest_digest"], sealed["manifest_digest"])
        self.assertEqual(packet["manifest"], sealed["manifest"])
        self.assertEqual(packet["destination"], DEST)
        runs_after = self.store.q1(
            "SELECT COUNT(*) AS n FROM check_runs WHERE revision_id=?",
            (self.rev,))["n"]
        self.assertEqual(runs_after, runs_before)  # no fresh run for a sealed preview

    def test_manifest_binds_declaration_assertion(self):
        manifest = submissions.build_manifest(self.store, self.rev,
                                              destination=DEST)
        self.assertEqual(manifest["declaration_assertion"]["assertion"], "none")
        digest_none = submissions.manifest_digest(manifest)
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="complete")
        manifest2 = submissions.build_manifest(self.store, self.rev,
                                               destination=DEST)
        self.assertNotEqual(submissions.manifest_digest(manifest2), digest_none)


class TestDispatchCoherence(Pr13Fixture):
    def test_destination_mismatch_refused(self):
        sub = self._seal()
        with self.assertRaises(ApiError) as ctx:
            submissions.record_dispatch(
                self.store, self.preparer, sub["id"], dispatch_ref="DSP-X",
                destination="Other desk (fictional)")
        self.assertEqual(ctx.exception.code, "DISPATCH_DESTINATION_MISMATCH")
        ok = submissions.record_dispatch(
            self.store, self.preparer, sub["id"], dispatch_ref="DSP-X",
            destination=DEST)
        self.assertEqual(ok["destination"], DEST)

    def test_dispatch_time_validated_and_normalised(self):
        sub = self._seal()
        with self.assertRaises(ApiError) as ctx:
            submissions.record_dispatch(
                self.store, self.preparer, sub["id"], dispatch_ref="DSP-D",
                dispatched_at="2026-10-09")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as ctx:
            submissions.record_dispatch(
                self.store, self.preparer, sub["id"], dispatch_ref="DSP-F",
                dispatched_at=clock.instant(days=1))
        self.assertEqual(ctx.exception.code, "TIME_INCONSISTENT")
        ok = submissions.record_dispatch(
            self.store, self.preparer, sub["id"], dispatch_ref="DSP-OK",
            dispatched_at="2026-10-09T10:00:00+05:30")
        self.assertEqual(ok["dispatched_at"], "2026-10-09T04:30:00Z")


class TestReceiptTerminality(Pr13Fixture):
    def test_reviewer_receipt_terminal_idempotent_with_recorder(self):
        sub = self._dispatched()
        first = submissions.record_reviewer_receipt(
            self.store, self.reviewer, sub["id"], receipt_ref="RVW-1")
        self.assertEqual(first["reviewer_received_by_person"], ROHAN)
        replay = submissions.record_reviewer_receipt(
            self.store, self.reviewer, sub["id"], receipt_ref="RVW-1")
        self.assertTrue(replay["duplicate"])
        self.assertEqual(replay["reviewer_receipt_ref"], "RVW-1")
        with self.assertRaises(ApiError) as ctx:
            submissions.record_reviewer_receipt(
                self.store, self.reviewer, sub["id"], receipt_ref="RVW-2")
        self.assertEqual(ctx.exception.code, "RECEIPT_ALREADY_RECORDED")

    def test_official_receipt_requires_dispatch_then_terminal(self):
        sub = self._seal()
        with self.assertRaises(ApiError) as ctx:
            submissions.record_official_receipt(
                self.store, self.officer, sub["id"], official_ref="OFF-EARLY")
        self.assertEqual(ctx.exception.code, "NOT_DISPATCHED")
        submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                    dispatch_ref="DSP-9")
        done = submissions.record_official_receipt(
            self.store, self.officer, sub["id"], official_ref="OFF-1")
        self.assertEqual(done["official_received_by_person"], MEERA)
        # Official filing is independent of reviewer receipt.
        self.assertEqual(done["reviewer_receipt_status"], "pending")
        replay = submissions.record_official_receipt(
            self.store, self.officer, sub["id"], official_ref="OFF-1")
        self.assertTrue(replay["duplicate"])
        with self.assertRaises(ApiError) as ctx:
            submissions.record_official_receipt(
                self.store, self.officer, sub["id"], official_ref="OFF-2")
        self.assertEqual(ctx.exception.code, "RECEIPT_ALREADY_RECORDED")

    def test_receipt_ref_unique_across_submissions(self):
        first = self._dispatched()
        submissions.record_official_receipt(self.store, self.officer,
                                            first["id"], official_ref="OFF-DUP")
        batch2 = cases.create_batch(self.store, self.preparer,
                                    project_id=self.pid,
                                    opening_litres_raw="1 kL",
                                    opening_state="measured")
        rev2 = batch2["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev2,
                           raw="1 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=rev2, assertion="none")
        sub2 = submissions.seal_revision(self.store, self.preparer,
                                         revision_id=rev2, destination=DEST)
        submissions.record_dispatch(self.store, self.preparer, sub2["id"],
                                    dispatch_ref="DSP-B")
        with self.assertRaises(ApiError) as ctx:
            submissions.record_official_receipt(self.store, self.officer,
                                                sub2["id"], official_ref="OFF-DUP")
        self.assertEqual(ctx.exception.code, "DUPLICATE_RECEIPT_REF")

    def test_receipt_time_validated(self):
        sub = self._dispatched()
        with self.assertRaises(ApiError):
            submissions.record_reviewer_receipt(
                self.store, self.reviewer, sub["id"], receipt_ref="RVW-G",
                received_at="not-a-date")
        with self.assertRaises(ApiError) as ctx:
            submissions.record_reviewer_receipt(
                self.store, self.reviewer, sub["id"], receipt_ref="RVW-G",
                received_at=clock.instant(days=1))
        self.assertEqual(ctx.exception.code, "TIME_INCONSISTENT")


if __name__ == "__main__":
    unittest.main()
