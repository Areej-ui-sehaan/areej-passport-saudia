"""PR-09 custody, PR-10/PR-37 evidence+lab, PR-36/A17 transport tests."""
import unittest

from app import cases, custody, evidence, transport
from app.seed import ASHA, FARAH, MEERA
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store


class Pr2Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)          # EPC sender/dispatcher
        self.recipient = actor(self.store, MEERA)        # utility recipient
        self.verifier = actor(self.store, FARAH)         # EPC org admin (verify scan/lab)
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]


class TestCustody(Pr2Fixture):
    def _sample(self, parent=None):
        return custody.create_sample(
            self.store, self.preparer, batch_revision_id=self.rev,
            parent_sample_id=parent, collection_actor="Field tech (fictional)",
            source_time="2026-10-07T16:40:00+05:30", seal_ref="SEAL-1")

    def test_sender_only_split_stays_unresolved(self):
        parent = self._sample()
        split_a = self._sample(parent["id"])  # sender assertion only
        split_b = self._sample(parent["id"])  # fully acknowledged
        for sample, accept in ((parent, True), (split_a, False), (split_b, True)):
            sent = custody.record_handoff(
                self.store, self.preparer, sample_id=sample["id"],
                sender_assertion="dispatched to lab (fictional)")
            if accept:
                custody.accept_handoff(
                    self.store, self.recipient,
                    handoff_id=sent["handoffs"][0]["id"],
                    acceptance_ref=f"RECV-{sample['id']}")
        result = custody.custody_completeness(self.store, self.rev)
        self.assertFalse(result["complete"])
        self.assertIn(split_a["id"], result["unresolved_sample_ids"])
        self.assertNotIn(split_b["id"], result["unresolved_sample_ids"])
        self.assertEqual(result["blockers"][0]["code"],
                         "UNRESOLVED_CUSTODY_HANDOFF")

    def test_sender_cannot_acknowledge_own_handoff(self):
        sample = self._sample()
        sent = custody.record_handoff(self.store, self.preparer,
                                      sample_id=sample["id"],
                                      sender_assertion="dispatched")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.preparer,
                                   handoff_id=sent["handoffs"][0]["id"],
                                   acceptance_ref="SELF-ACK")
        self.assertEqual(ctx.exception.status, 403)

    def test_acceptance_idempotent_and_conflicting_replay_refused(self):
        sample = self._sample()
        sent = custody.record_handoff(self.store, self.preparer,
                                      sample_id=sample["id"],
                                      sender_assertion="dispatched")
        hid = sent["handoffs"][0]["id"]
        custody.accept_handoff(self.store, self.recipient, handoff_id=hid,
                               acceptance_ref="LAB-ACK-1")
        again = custody.accept_handoff(self.store, self.recipient, handoff_id=hid,
                                       acceptance_ref="LAB-ACK-1")
        self.assertEqual(again["handoffs"][0]["receipt_status"], "accepted")
        with self.assertRaises(ApiError) as ctx:
            custody.accept_handoff(self.store, self.recipient, handoff_id=hid,
                                   acceptance_ref="LAB-ACK-OTHER")
        self.assertEqual(ctx.exception.code, "HANDOFF_ALREADY_ACCEPTED")


class TestEvidence(Pr2Fixture):
    def _v1(self):
        return evidence.record_evidence_file(
            self.store, self.preparer, issuer="LabCo (fictional)",
            report_id="RPT-1", issue_time="2026-10-08T10:00:00+05:30",
            method="APHA 4500", result_text="pH 7.1", unit="mg/L",
            raw_content=b"report v1 bytes", batch_revision_id=self.rev)

    def test_corrected_report_preserves_both_and_flags_review(self):
        v1 = self._v1()
        v2 = evidence.record_evidence_file(
            self.store, self.preparer, issuer="LabCo (fictional)",
            report_id="RPT-1", issue_time="2026-10-09T10:00:00+05:30",
            method="APHA 4500", result_text="pH 7.4 corrected", unit="mg/L",
            raw_content=b"report v2 corrected bytes",
            batch_revision_id=self.rev, supersedes_id=v1["id"])
        self.assertEqual(v2["immutable_version"], 2)
        self.assertEqual(v2["flagged_for_review"], [v1["id"]])
        self.assertTrue(v2["requires_decision_review"])
        preserved = evidence.get_evidence_file(self.store, self.preparer, v1["id"])
        self.assertEqual(preserved["raw_digest"], v1["raw_digest"])
        self.assertEqual(preserved["result_text"], "pH 7.1")
        diff = evidence.diff_evidence_files(self.store, self.preparer, v2["id"])
        fields = {d["field"] for d in diff["diffs"]}
        self.assertTrue({"result_text", "raw_digest"} <= fields)
        self.assertTrue(diff["both_preserved"])

    def test_byte_identical_reimport_is_noop_and_conflict_refused(self):
        v1 = self._v1()
        dup = evidence.record_evidence_file(
            self.store, self.preparer, issuer="LabCo (fictional)",
            report_id="RPT-1", raw_content=b"report v1 bytes",
            batch_revision_id=self.rev, immutable_version=1)
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["id"], v1["id"])
        with self.assertRaises(ApiError) as ctx:
            evidence.record_evidence_file(
                self.store, self.preparer, issuer="LabCo (fictional)",
                report_id="RPT-1", raw_content=b"different bytes",
                batch_revision_id=self.rev, immutable_version=1)
        self.assertEqual(ctx.exception.code, "EVIDENCE_VERSION_CONFLICT")

    def test_out_of_scope_certificate_preserves_report_but_fails_mandatory(self):
        ev = self._v1()
        cert = evidence.record_lab_certificate(
            self.store, self.preparer, certificate_number="NABL-DEMO-1",
            valid_from="2026-01-01", valid_to="2026-12-31",
            scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
        verdict = evidence.attest_evidence(
            self.store, self.verifier, evidence_id=ev["id"],
            certificate_id=cert["id"], matrix_reported="WASTEWATER")
        self.assertEqual(verdict["status"], "out_of_scope")
        result = evidence.mandatory_evidence_test(
            self.store, self.preparer, ev["id"], required_matrix="WASTEWATER")
        self.assertFalse(result["satisfied"])
        self.assertTrue(result["report_preserved"])
        self.assertIsNotNone(evidence.get_evidence_file(
            self.store, self.preparer, ev["id"]))

    def test_in_scope_cleared_evidence_satisfies_and_split_record_cannot(self):
        ev = self._v1()
        cert = evidence.record_lab_certificate(
            self.store, self.preparer, certificate_number="NABL-DEMO-2",
            valid_from="2025-01-01", valid_to="2026-12-31",
            scopes=[{"matrix": "WASTEWATER"}])
        evidence.attest_evidence(self.store, self.verifier, evidence_id=ev["id"],
                                 certificate_id=cert["id"],
                                 matrix_reported="WASTEWATER")
        evidence.set_scan_status(self.store, self.verifier, ev["id"], "cleared")
        # ADR 15: a rule may only use human-accepted evidence.
        evidence.set_review_status(self.store, self.verifier, ev["id"], "accepted")
        self.assertTrue(evidence.mandatory_evidence_test(
            self.store, self.preparer, ev["id"],
            required_matrix="WASTEWATER")["satisfied"])
        # A second report with only an ordinary custody split behind it has no
        # official reference and must still fail (PR-37).
        bare = evidence.record_evidence_file(
            self.store, self.preparer, issuer="LabCo (fictional)",
            report_id="RPT-9", raw_content=b"bare", batch_revision_id=self.rev)
        evidence.set_scan_status(self.store, self.verifier, bare["id"], "cleared")
        evidence.set_review_status(self.store, self.verifier, bare["id"], "accepted")
        result = evidence.mandatory_evidence_test(
            self.store, self.preparer, bare["id"], required_matrix="WASTEWATER")
        self.assertFalse(result["satisfied"])
        self.assertEqual(result["blockers"][0]["code"],
                         "MISSING_OFFICIAL_REFERENCE")

    def test_expired_certificate_is_out_of_scope(self):
        ev = self._v1()
        cert = evidence.record_lab_certificate(
            self.store, self.preparer, certificate_number="OLD-1",
            valid_from="2024-01-01", valid_to="2024-12-31",
            scopes=[{"matrix": "WASTEWATER"}])
        verdict = evidence.verify_lab_scope(self.store, ev["id"], cert["id"],
                                            "WASTEWATER")
        self.assertEqual(verdict["status"], "out_of_scope")
        self.assertIn("CERTIFICATE_EXPIRED", verdict["reasons"])


class TestTransportA17(Pr2Fixture):
    def _dispatch(self, ref, litres):
        return transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref=ref, declared_litres_raw=litres)

    def test_a17_full_reconciliation_to_700_litres(self):
        route1 = self._dispatch("D-ROUTE1", "4.5 kL")
        # PR-36: the accepted portion closes a trip only with the receiver's own
        # record, so each receipt names its source document.
        transport.record_receipt(self.store, self.recipient,
                                 consignment_id=route1["id"],
                                 receipt_ref="RCPT-R1",
                                 accepted_litres_raw="4.5 kL",
                                 source="Network receiving log NR-1 (fictional)")
        route2 = self._dispatch("D-7", "7 kL")
        out = transport.record_receipt(
            self.store, self.recipient, consignment_id=route2["id"],
            receipt_ref="RCPT-D7", accepted_litres_raw="6.8 kL",
            returned_litres_raw="0.2 kL",
            source="Receiving slip RS-7 (fictional)")
        recon = out["reconciliation"]
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["site_balance_litres"], "700")
        self.assertEqual(recon["total_accepted_litres"], "11300")
        self.assertTrue(self.store.verify_chain())

    def test_duplicate_receipt_adds_nothing_and_conflict_refused(self):
        cons = self._dispatch("D-7", "7 kL")
        transport.record_receipt(self.store, self.recipient,
                                 consignment_id=cons["id"],
                                 receipt_ref="RCPT-1",
                                 accepted_litres_raw="6.8 kL",
                                 returned_litres_raw="0.2 kL",
                                 source="Receiving slip RS-1 (fictional)")
        dup = transport.record_receipt(self.store, self.recipient,
                                       consignment_id=cons["id"],
                                       receipt_ref="RCPT-1",
                                       accepted_litres_raw="6.8 kL",
                                       returned_litres_raw="0.2 kL",
                                       source="Receiving slip RS-1 (fictional)")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["reconciliation"]["total_accepted_litres"], "6800")
        with self.assertRaises(ApiError) as ctx:
            transport.record_receipt(self.store, self.recipient,
                                     consignment_id=cons["id"],
                                     receipt_ref="RCPT-1",
                                     accepted_litres_raw="1 kL")
        self.assertEqual(ctx.exception.code, "RECEIPT_CONFLICT")
        with self.assertRaises(ApiError) as over:
            transport.record_receipt(self.store, self.recipient,
                                     consignment_id=cons["id"],
                                     receipt_ref="RCPT-2",
                                     accepted_litres_raw="1 kL")
        self.assertEqual(over.exception.code, "RECEIPT_EXCEEDS_DECLARED")

    def test_missing_destination_proof_leaves_trip_open(self):
        self._dispatch("D-OPEN", "7 kL")
        recon = transport.reconcile_batch(self.store, self.preparer,
                                          self.batch["id"])
        self.assertEqual(recon["status"], "open")
        self.assertTrue(recon["site_balance_tentative"])
        self.assertEqual(recon["open_trips"][0]["in_transit_litres"], "7000")
        self.assertFalse(recon["open_trips"][0]["has_destination_evidence"])

    def test_waste_document_recorded_separately_without_double_counting(self):
        cons = self._dispatch("D-7", "7 kL")
        transport.record_receipt(self.store, self.recipient,
                                 consignment_id=cons["id"],
                                 receipt_ref="RCPT-1",
                                 accepted_litres_raw="6.8 kL",
                                 returned_litres_raw="0.2 kL",
                                 source="Receiving slip RS-1 (fictional)")
        before = transport.reconcile_batch(self.store, self.preparer,
                                           self.batch["id"])
        transport.record_waste_document(self.store, self.preparer,
                                        consignment_id=cons["id"],
                                        doc_type="HAZ_WASTE_MANIFEST",
                                        reference="MAN-1 (fictional)")
        after = transport.reconcile_batch(self.store, self.preparer,
                                          self.batch["id"])
        self.assertEqual(before["site_balance_litres"],
                         after["site_balance_litres"])
        self.assertEqual(after["total_accepted_litres"], "6800")

    def test_unknown_opening_yields_unknown_balance_not_zero(self):
        bare = cases.create_batch(self.store, self.preparer,
                                  project_id=self.pid)
        transport.create_consignment(self.store, self.preparer,
                                     batch_id=bare["id"], dispatch_ref="D-X",
                                     declared_litres_raw="1 kL")
        recon = transport.reconcile_batch(self.store, self.preparer, bare["id"])
        self.assertEqual(recon["status"], "unknown_balance")
        self.assertIsNone(recon["site_balance_litres"])


if __name__ == "__main__":
    unittest.main()
