"""PR-36 over HTTP: the A17 replay, the proof that closes a trip, the waste set.

A17's four sentences are all reachable from the API: the replay ends at a 700 L
balance, a duplicate receipt adds nothing, a missing receiver record leaves the
trip open, and a receiver record that arrives later closes it.  The same tests
drive the proposed-trip path, the rejection disposition and the waste catalogue,
because those are the events PRD section 09 says must not double-count.
"""
import unittest

from tests.test_http_pr24 import Pr24HttpFixture


class Pr36HttpFixture(Pr24HttpFixture):
    def batch(self, opening="12 kL"):
        status, batch = self.call(
            "POST", "/v1/batches",
            {"project_id": self.pid, "opening_litres_raw": opening,
             "opening_state": "measured",
             "event_purpose": "COMMISSIONING_DISCHARGE"},
            token=self.preparer_tok)
        self.assertEqual(status, 201, batch)
        return batch

    def dispatch(self, batch, ref, litres, **extra):
        body = {"batch_id": batch["id"], "dispatch_ref": ref,
                "declared_litres_raw": litres}
        body.update(extra)
        return self.call("POST", "/v1/consignments", body, token=self.preparer_tok)

    def receive(self, cons, ref, **body):
        body.setdefault("source", "Receiving slip (fictional)")
        body["receipt_ref"] = ref
        return self.call("POST", f"/v1/consignments/{cons['id']}/receipts",
                         body, token=self.officer_tok)

    def reconcile(self, batch):
        return self.call("GET", f"/v1/batches/{batch['id']}/reconciliation",
                         token=self.preparer_tok)


class TestA17OverHttp(Pr36HttpFixture):
    def test_the_replay_ends_at_700_litres_and_a_duplicate_adds_nothing(self):
        batch = self.batch()
        status, route1 = self.dispatch(batch, "D-ROUTE1", "4.5 kL")
        self.assertEqual(status, 201, route1)
        status, _ = self.receive(route1, "RCPT-R1", accepted_litres_raw="4.5 kL",
                                 source="Network receiving log NR-1 (fictional)")
        self.assertEqual(status, 201)
        status, route2 = self.dispatch(batch, "D-7", "7 kL")
        self.assertEqual(status, 201, route2)
        status, out = self.receive(route2, "RCPT-D7", accepted_litres_raw="6.8 kL",
                                   returned_litres_raw="0.2 kL",
                                   source="Receiving slip RS-7 (fictional)")
        self.assertEqual(status, 201, out)
        self.assertTrue(out["proven"])
        status, dup = self.receive(route2, "RCPT-D7", accepted_litres_raw="6.8 kL",
                                   returned_litres_raw="0.2 kL",
                                   source="Receiving slip RS-7 (fictional)")
        self.assertEqual((status, dup["duplicate"]), (200, True))
        status, recon = self.reconcile(batch)
        self.assertEqual(status, 200, recon)
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["site_balance_litres"], "700")
        self.assertEqual(recon["total_accepted_litres"], "11300")
        self.assertEqual(recon["custody"]["at_source_litres"], "700")
        self.assertEqual(recon["custody"]["unexplained_litres"], "0")
        self.assertTrue(recon["custody"]["closes"])

    def test_missing_destination_evidence_leaves_the_trip_open(self):
        batch = self.batch()
        status, cons = self.dispatch(batch, "D-OPEN", "7 kL")
        self.assertEqual(status, 201, cons)
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["status"], "open")
        self.assertEqual(recon["open_trips"][0]["in_transit_litres"], "7000")
        self.assertEqual(recon["open_trips"][0]["codes"],
                         ["AWAITING_DESTINATION_RECORD"])
        self.assertEqual(recon["custody"]["unexplained_litres"], "7000")

    def test_a_receiver_record_arriving_later_closes_the_trip(self):
        batch = self.batch()
        status, cons = self.dispatch(batch, "D-GATE", "7 kL")
        status, out = self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL",
                                   returned_litres_raw="0.2 kL", source="")
        self.assertEqual(status, 201, out)
        self.assertFalse(out["proven"])
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["status"], "open")
        self.assertEqual(recon["open_trips"][0]["codes"], ["DESTINATION_PROOF_MISSING"])
        self.assertEqual(recon["open_trips"][0]["unproven_accepted_litres"], "6800")
        status, proof = self.call(
            "POST", f"/v1/consignments/{cons['id']}/destination-proofs",
            {"reference": "RS-7 (fictional)", "receipt_ref": "RCPT-GATE",
             "proof_type": "RECEIVER_RECORD",
             "observed_at": "2026-10-08T10:05:00+05:30"},
            token=self.officer_tok)
        self.assertEqual(status, 201, proof)
        self.assertFalse(proof["duplicate"])
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["total_proven_accepted_litres"], "6800")

    def test_a_proposed_trip_moves_nothing_until_it_is_dispatched_once(self):
        batch = self.batch()
        status, cons = self.dispatch(batch, "D-PLAN", "7 kL", trip_state="proposed",
                                     destination_ref="CETP yard (fictional)",
                                     carrier="Carrier demo (fictional)")
        self.assertEqual(status, 201, cons)
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["reserved_litres"], "7000")
        self.assertEqual(recon["total_in_transit_litres"], "0")
        status, early = self.receive(cons, "RCPT-EARLY", accepted_litres_raw="7 kL")
        self.assertEqual(status, 422, early)
        self.assertEqual(early["code"], "TRIP_NOT_DISPATCHED")
        status, out = self.call(
            "POST", f"/v1/consignments/{cons['id']}/dispatch",
            {"challan_ref": "CH-1 (fictional)",
             "dispatched_at": "2026-10-08T07:30:00+05:30"},
            token=self.preparer_tok)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["trip_state"], "dispatched")
        status, again = self.call(
            "POST", f"/v1/consignments/{cons['id']}/dispatch", {},
            token=self.preparer_tok)
        self.assertEqual(status, 422, again)
        self.assertEqual(again["code"], "ALREADY_DISPATCHED")
        self.assertEqual(self.reconcile(batch)[1]["total_in_transit_litres"], "7000")


class TestWasteAndRejectionOverHttp(Pr36HttpFixture):
    def test_a_waste_document_is_recorded_separately_and_typed(self):
        batch = self.batch()
        status, cons = self.dispatch(batch, "D-W", "7 kL")
        status, out = self.call(
            "POST", f"/v1/consignments/{cons['id']}/waste-documents",
            {"doc_type": "SOME LETTERHEAD", "reference": "X"},
            token=self.preparer_tok)
        self.assertEqual(status, 422, out)
        self.assertEqual(out["code"], "UNKNOWN_WASTE_DOCUMENT_TYPE")
        status, out = self.call(
            "POST", f"/v1/consignments/{cons['id']}/waste-documents",
            {"doc_type": "MANIFEST", "reference": "MAN-1 (fictional)",
             "regime": "HAZARDOUS_AND_OTHER_WASTES_2016"},
            token=self.preparer_tok)
        self.assertEqual(status, 422, out)
        self.assertEqual(out["code"], "WASTE_DETERMINATION_REQUIRED")
        status, out = self.call(
            "POST", f"/v1/consignments/{cons['id']}/waste-documents",
            {"doc_type": "MANIFEST", "reference": "MAN-1 (fictional)",
             "regime": "HAZARDOUS_AND_OTHER_WASTES_2016",
             "determination_ref": "EHS determination EHS-1 (fictional)",
             "counted_litres_raw": "3 kL"},
            token=self.preparer_tok)
        self.assertEqual(status, 201, out)
        doc = out["waste_documents"][0]
        self.assertIs(doc["enters_volume_identity"], False)
        self.assertEqual(out["custody"]["waste"]["missing_types"], ["AUTHORISATION"])
        self.assertEqual(self.reconcile(batch)[1]["total_in_transit_litres"], "7000")

    def test_a_rejection_is_disposed_of_explicitly(self):
        batch = self.batch()
        status, cons = self.dispatch(batch, "D-REJ", "7 kL")
        status, out = self.receive(cons, "RCPT-REJ", accepted_litres_raw="6 kL",
                                   rejected_litres_raw="1 kL",
                                   exceptions="Out of specification (fictional)")
        self.assertEqual(status, 201, out)
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["open_trips"][0]["codes"],
                         ["REJECTION_AWAITING_DISPOSITION"])
        status, out = self.call(
            "POST", f"/v1/consignments/{cons['id']}/rejection-dispositions",
            {"receipt_ref": "RCPT-REJ", "disposition": "returned",
             "reference": "Return note RN-1 (fictional)"},
            token=self.officer_tok)
        self.assertEqual(status, 201, out)
        self.assertEqual(out["custody"]["rejected_awaiting_disposition_litres"], "0")
        status, recon = self.reconcile(batch)
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["custody"]["rejected_back_at_source_litres"], "1000")


if __name__ == "__main__":
    unittest.main()
