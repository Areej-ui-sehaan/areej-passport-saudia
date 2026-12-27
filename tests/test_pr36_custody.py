"""PR-36 / A17: dispatch, custody, proof, partial acceptance, rejection, waste.

A17 is a replay: "Replay the 7 kL trip with 6.8 kL accepted and 0.2 kL returned.
Confirm 0.7 kL site balance. Duplicate receipt adds nothing. Missing destination
evidence leaves the trip open."

The tests below walk PRD section 09's event table in order — proposed trip, gate
out, partial acceptance, rejection, return, closure — and assert both halves of
every event: the amount that moves, and where the material now is. The second
half is what stops a ledger from double-counting: material that is in transit,
accepted, returned, rejected or reused is in exactly one place, and anything that
is in none of them is named *unexplained* rather than being absorbed into the
site balance.
"""
from __future__ import annotations

import unittest
from decimal import Decimal

from app import actuals, cases, closeout, transport
from app.errors import ApiError
from app.seed import ASHA, MEERA
from tests.test_iteration6_status_holds import StatusFixture


class TransportFixture(StatusFixture):
    """A 12 kL opening batch that can dispatch, receive and close."""

    def dispatch(self, ref, litres, **kw):
        return transport.create_consignment(
            self.store, self.preparer, batch_id=self.batch["id"],
            dispatch_ref=ref, declared_litres_raw=litres, **kw)

    def receive(self, cons, ref, **kw):
        return transport.record_receipt(
            self.store, self.recipient_token(), consignment_id=cons["id"],
            receipt_ref=ref, **kw)

    def recipient_token(self):
        # The receiving organisation's officer records the receipt (PR-2 roles).
        return self.officer

    def reconcile(self):
        return transport.reconcile_batch(self.store, self.officer, self.batch["id"])

    def a17(self):
        route1 = self.dispatch("D-ROUTE1", "4.5 kL")
        self.receive(route1, "RCPT-R1", accepted_litres_raw="4.5 kL",
                     source="Network receiving log NR-1 (fictional)")
        route2 = self.dispatch("D-7", "7 kL")
        self.receive(route2, "RCPT-D7", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL",
                     source="Receiving slip RS-7 (fictional)")
        return route1, route2


class TestA17Replay(TransportFixture):
    def test_the_seven_kilolitre_trip_replays_to_a_700_litre_balance(self):
        self.a17()
        recon = self.reconcile()
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["opening_litres"], "12000")
        self.assertEqual(recon["site_balance_litres"], "700")
        self.assertEqual(recon["total_dispatched_litres"], "11500")
        self.assertEqual(recon["total_accepted_litres"], "11300")
        self.assertEqual(recon["total_returned_litres"], "200")
        self.assertEqual(recon["total_in_transit_litres"], "0")
        self.assertFalse(recon["site_balance_tentative"])
        # 4.5 + 6.8 + 0.7 = 12, with the 0.2 return inside the 0.7.
        custody = recon["custody"]
        self.assertEqual(custody["at_source_litres"], "700")
        self.assertEqual(custody["accepted_at_destination_litres"], "11300")
        self.assertEqual(custody["returned_to_source_litres"], "200")
        self.assertEqual(custody["unexplained_litres"], "0")
        self.assertTrue(custody["closes"])
        self.assertTrue(custody["matches_opening"])
        self.assertEqual(recon["available_litres"], "700")

    def test_the_return_is_not_counted_as_newly_produced_water(self):
        self.a17()
        recon = self.reconcile()
        # A return is inside the site balance, never an addition to it.
        self.assertEqual(recon["site_balance_litres"],
                         recon["custody"]["at_source_litres"])
        self.assertLessEqual(int(recon["custody"]["returned_to_source_litres"]),
                             int(recon["custody"]["at_source_litres"]))

    def test_a_duplicate_receipt_adds_nothing(self):
        _, route2 = self.a17()
        before = self.reconcile()
        dup = self.receive(route2, "RCPT-D7", accepted_litres_raw="6.8 kL",
                           returned_litres_raw="0.2 kL",
                           source="Receiving slip RS-7 (fictional)")
        self.assertTrue(dup["duplicate"])
        after = self.reconcile()
        self.assertEqual(after["total_accepted_litres"],
                         before["total_accepted_litres"])
        self.assertEqual(after["site_balance_litres"], "700")
        self.assertEqual(len(self.store.q(
            "SELECT id FROM consignment_receipts WHERE consignment_id=?",
            (route2["id"],))), 1)
        with self.assertRaises(ApiError) as ctx:
            self.receive(route2, "RCPT-D7", accepted_litres_raw="1 kL")
        self.assertEqual(ctx.exception.code, "RECEIPT_CONFLICT")
        with self.assertRaises(ApiError) as over:
            self.receive(route2, "RCPT-EXTRA", accepted_litres_raw="1 kL")
        self.assertEqual(over.exception.code, "RECEIPT_EXCEEDS_DECLARED")

    def test_receipts_never_sum_past_the_declared_trip(self):
        cons = self.dispatch("D-7", "7 kL")
        self.receive(cons, "RCPT-A", accepted_litres_raw="6 kL")
        self.receive(cons, "RCPT-B", rejected_litres_raw="1 kL")
        with self.assertRaises(ApiError) as ctx:
            self.receive(cons, "RCPT-C", accepted_litres_raw="1 L")
        self.assertEqual(ctx.exception.code, "RECEIPT_EXCEEDS_DECLARED")
        self.assertEqual(self.reconcile()["total_in_transit_litres"], "0")


class TestMissingDestinationEvidence(TransportFixture):
    def test_a_trip_with_no_receiver_record_stays_open(self):
        self.dispatch("D-OPEN", "7 kL")
        recon = self.reconcile()
        self.assertEqual(recon["status"], "open")
        self.assertTrue(recon["site_balance_tentative"])
        self.assertEqual(recon["open_trips"][0]["in_transit_litres"], "7000")
        self.assertFalse(recon["open_trips"][0]["has_destination_evidence"])
        self.assertEqual(recon["open_trips"][0]["codes"],
                         ["AWAITING_DESTINATION_RECORD"])
        self.assertEqual(recon["custody"]["unexplained_litres"], "7000")
        self.assertFalse(recon["custody"]["closes"])
        self.assertIn("UNEXPLAINED_MATERIAL",
                      [b["code"] for b in recon["blockers"]])

    def test_a_gate_record_alone_is_not_destination_proof(self):
        cons = self.dispatch("D-GATE", "7 kL")
        self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL")
        recon = self.reconcile()
        # Accounted, but unproven: the litres moved, the proof did not arrive.
        self.assertEqual(recon["total_accepted_litres"], "6800")
        self.assertEqual(recon["total_proven_accepted_litres"], "0")
        self.assertEqual(recon["total_in_transit_litres"], "0")
        self.assertEqual(recon["status"], "open")
        trip = recon["open_trips"][0]
        self.assertEqual(trip["unproven_accepted_litres"], "6800")
        self.assertEqual(trip["codes"], ["DESTINATION_PROOF_MISSING"])
        self.assertTrue(trip["has_destination_evidence"])
        self.assertFalse(trip["has_destination_proof"])
        self.assertEqual(recon["custody"]["unexplained_litres"], "6800")

    def test_the_receivers_record_arriving_later_closes_the_trip(self):
        cons = self.dispatch("D-GATE", "7 kL")
        self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL")
        proof = transport.record_destination_proof(
            self.store, self.officer, cons["id"], reference="RS-7 (fictional)",
            receipt_ref="RCPT-GATE", issuer_ref="ORG-UTIL-DEMO",
            observed_at="2026-10-08T10:05:00+05:30")
        self.assertFalse(proof["duplicate"])
        recon = self.reconcile()
        self.assertEqual(recon["status"], "reconciled")
        self.assertEqual(recon["total_proven_accepted_litres"], "6800")
        self.assertEqual(recon["open_trips"], [])
        self.assertEqual(recon["site_balance_litres"], "5200")

    def test_a_partial_proof_leaves_only_the_remainder_unproven(self):
        cons = self.dispatch("D-GATE", "7 kL")
        self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL")
        transport.record_destination_proof(
            self.store, self.officer, cons["id"], reference="Weighbridge W-1 (fictional)",
            proof_type="WEIGHBRIDGE_SLIP", proven_litres_raw="6 kL")
        trip = self.reconcile()["open_trips"][0]
        self.assertEqual(trip["unproven_accepted_litres"], "800")
        self.assertEqual(self.reconcile()["status"], "open")

    def test_proof_types_and_receipts_are_checked(self):
        cons = self.dispatch("D-GATE", "7 kL")
        self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL")
        with self.assertRaises(ApiError) as ctx:
            transport.record_destination_proof(
                self.store, self.officer, cons["id"], reference="X",
                proof_type="SOMEONE_SAID_SO")
        self.assertEqual(ctx.exception.code, "VALIDATION_FAILED")
        with self.assertRaises(ApiError) as unknown:
            transport.record_destination_proof(
                self.store, self.officer, cons["id"], reference="X",
                receipt_ref="RCPT-GHOST")
        self.assertEqual(unknown.exception.code, "PROOF_RECEIPT_UNKNOWN")


class TestPartialAcceptanceRejectionReturn(TransportFixture):
    def test_partial_acceptance_keeps_the_balance_in_transit(self):
        cons = self.dispatch("D-PART", "7 kL")
        self.receive(cons, "RCPT-PART", accepted_litres_raw="3 kL",
                     source="Receiving slip RS-3 (fictional)")
        recon = self.reconcile()
        self.assertEqual(recon["total_in_transit_litres"], "4000")
        self.assertEqual(recon["site_balance_litres"], "9000")
        trip = recon["open_trips"][0]
        self.assertEqual(trip["in_transit_litres"], "4000")
        self.assertEqual(trip["codes"], ["AWAITING_DESTINATION_RECORD"])

    def test_a_rejection_earns_no_destination_credit_and_keeps_its_custody(self):
        cons = self.dispatch("D-REJ", "7 kL")
        self.receive(cons, "RCPT-REJ", accepted_litres_raw="6 kL",
                     rejected_litres_raw="1 kL",
                     source="Receiving slip RS-REJ (fictional)",
                     exceptions_text="Tank wash water out of specification (fictional)")
        recon = self.reconcile()
        self.assertEqual(recon["total_accepted_litres"], "6000")
        self.assertEqual(recon["site_balance_litres"], "6000")
        self.assertEqual(recon["total_rejected_litres"], "1000")
        trip = recon["open_trips"][0]
        self.assertEqual(trip["rejected_awaiting_disposition_litres"], "1000")
        self.assertEqual(trip["codes"], ["REJECTION_AWAITING_DISPOSITION"])
        custody = recon["custody"]
        self.assertEqual(custody["rejected_awaiting_disposition_litres"], "1000")
        self.assertEqual(custody["accepted_at_destination_litres"], "6000")
        self.assertTrue(custody["matches_opening"])
        # No other site is selected on the operator's behalf.
        self.assertEqual(len(self.store.q(
            "SELECT id FROM consignments WHERE batch_id=?", (self.batch["id"],))), 1)

    def test_a_disposition_says_where_rejected_material_went(self):
        cons = self.dispatch("D-REJ", "7 kL")
        self.receive(cons, "RCPT-REJ", accepted_litres_raw="6 kL",
                     rejected_litres_raw="1 kL",
                     source="Receiving slip RS-REJ (fictional)")
        transport.record_rejection_disposition(
            self.store, self.officer, cons["id"], receipt_ref="RCPT-REJ",
            disposition="returned", reference="Return note RN-1 (fictional)",
            custody_holder_ref="ORG-UTIL-DEMO")
        recon = self.reconcile()
        self.assertEqual(recon["total_rejected_litres"], "1000")
        self.assertEqual(recon["open_trips"], [])
        self.assertEqual(recon["custody"]["rejected_awaiting_disposition_litres"], "0")
        # Returned rejected material is back at source, not merely "gone".
        self.assertEqual(recon["custody"]["rejected_back_at_source_litres"], "1000")
        self.assertEqual(recon["custody"]["at_source_litres"], "6000")
        self.assertEqual(recon["status"], "reconciled")

    def test_a_disposition_needs_a_rejection_and_a_valid_kind(self):
        cons = self.dispatch("D-OK", "7 kL")
        self.receive(cons, "RCPT-OK", accepted_litres_raw="7 kL",
                     source="Receiving slip RS-OK (fictional)")
        with self.assertRaises(ApiError) as ctx:
            transport.record_rejection_disposition(
                self.store, self.officer, cons["id"], receipt_ref="RCPT-OK",
                disposition="returned", reference="RN (fictional)")
        self.assertEqual(ctx.exception.code, "NOT_A_REJECTION_RECEIPT")
        cons2 = self.dispatch("D-REJ2", "4 kL")
        self.receive(cons2, "RCPT-REJ2", rejected_litres_raw="4 kL")
        with self.assertRaises(ApiError) as bad:
            transport.record_rejection_disposition(
                self.store, self.officer, cons2["id"], receipt_ref="RCPT-REJ2",
                disposition="abandoned", reference="RN (fictional)")
        self.assertEqual(bad.exception.code, "VALIDATION_FAILED")


class TestProposedTripsAndBounds(TransportFixture):
    def test_a_proposed_trip_reserves_stock_without_moving_it(self):
        cons = self.dispatch("D-PLAN", "7 kL", trip_state="proposed",
                             destination_ref="CETP yard (fictional)",
                             carrier="Carrier demo (fictional)")
        self.assertEqual(cons["trip_state"], "proposed")
        recon = self.reconcile()
        self.assertEqual(recon["total_dispatched_litres"], "0")
        self.assertEqual(recon["total_in_transit_litres"], "0")
        self.assertEqual(recon["reserved_litres"], "7000")
        self.assertEqual(recon["available_litres"], "5000")
        self.assertEqual(recon["site_balance_litres"], "12000")
        self.assertEqual(recon["trips"][0]["custody"]["state"], "proposed")

    def test_a_proposal_cannot_be_received_before_it_is_dispatched(self):
        cons = self.dispatch("D-PLAN", "7 kL", trip_state="proposed",
                             destination_ref="CETP yard (fictional)",
                             carrier="Carrier demo (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.receive(cons, "RCPT-EARLY", accepted_litres_raw="7 kL")
        self.assertEqual(ctx.exception.code, "TRIP_NOT_DISPATCHED")

    def test_dispatch_moves_a_proposal_once_and_only_once(self):
        cons = self.dispatch("D-PLAN", "7 kL", trip_state="proposed",
                             destination_ref="CETP yard (fictional)",
                             carrier="Carrier demo (fictional)")
        out = transport.dispatch_trip(
            self.store, self.preparer, cons["id"], challan_ref="CH-1 (fictional)",
            custodian_person_id=ASHA, custodian_org_id="ORG-EPC-DEMO",
            dispatched_at="2026-10-08T07:30:00+05:30")
        self.assertEqual(out["trip_state"], "dispatched")
        recon = self.reconcile()
        self.assertEqual(recon["total_in_transit_litres"], "7000")
        self.assertEqual(recon["reserved_litres"], "0")
        with self.assertRaises(ApiError) as ctx:
            transport.dispatch_trip(self.store, self.preparer, cons["id"])
        self.assertEqual(ctx.exception.code, "ALREADY_DISPATCHED")
        self.assertEqual(self.reconcile()["total_in_transit_litres"], "7000")

    def test_a_proposal_needs_a_destination_and_a_transporter(self):
        with self.assertRaises(ApiError) as ctx:
            self.dispatch("D-PLAN", "7 kL", trip_state="proposed",
                          carrier="Carrier demo (fictional)")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertEqual(ctx.exception.extra.get("missing_field"),
                         "destination_ref (the proposed destination)")
        with self.assertRaises(ApiError) as no_carrier:
            self.dispatch("D-PLAN", "7 kL", trip_state="proposed",
                          destination_ref="CETP yard (fictional)")
        self.assertEqual(no_carrier.exception.code, "MISSING_BASIS")

    def test_reservations_and_dispatches_are_bounded_by_the_stock(self):
        self.dispatch("D-ALL", "11.5 kL")
        with self.assertRaises(ApiError) as reserved:
            self.dispatch("D-MORE", "1 kL", trip_state="proposed",
                          destination_ref="CETP yard (fictional)",
                          carrier="Carrier demo (fictional)")
        self.assertEqual(reserved.exception.code, "RESERVATION_EXCEEDS_BALANCE")
        self.assertEqual(reserved.exception.extra["available_litres"], "500")
        with self.assertRaises(ApiError) as over:
            self.dispatch("D-OVER", "13 kL")
        self.assertEqual(over.exception.code, "OVER_DISPATCH")

    def test_a_duplicate_dispatch_reference_is_refused(self):
        self.dispatch("D-7", "1 kL")
        with self.assertRaises(ApiError) as ctx:
            self.dispatch("D-7", "1 kL")
        self.assertEqual(ctx.exception.code, "DUPLICATE_DISPATCH_REF")


class TestWasteDocumentsAreSeparate(TransportFixture):
    def classified_trip(self, docs):
        cons = self.dispatch("D-W", "7 kL")
        self.receive(cons, "RCPT-W", accepted_litres_raw="7 kL",
                     source="Receiving slip RS-W (fictional)")
        for doc_type, reference in docs:
            transport.record_waste_document(
                self.store, self.preparer, consignment_id=cons["id"],
                doc_type=doc_type, reference=reference,
                regime=transport.HAZARDOUS,
                determination_ref="EHS determination EHS-1 (fictional)")
        return cons

    def test_a_waste_document_never_enters_the_volume_identity(self):
        cons = self.dispatch("D-W", "7 kL")
        self.receive(cons, "RCPT-W", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL",
                     source="Receiving slip RS-W (fictional)")
        before = self.reconcile()
        out = transport.record_waste_document(
            self.store, self.preparer, consignment_id=cons["id"],
            doc_type="MANIFEST", reference="MAN-1 (fictional)",
            regime=transport.HAZARDOUS,
            determination_ref="EHS determination EHS-1 (fictional)",
            counted_litres_raw="3 kL")
        after = self.reconcile()
        self.assertEqual(before["site_balance_litres"], after["site_balance_litres"])
        self.assertEqual(after["total_accepted_litres"], "6800")
        doc = out["waste_documents"][0]
        self.assertFalse(doc["enters_volume_identity"])
        self.assertEqual(doc["counted_litres"], "3000")
        self.assertEqual(doc["regime"], transport.HAZARDOUS)

    def test_an_unknown_document_kind_is_refused_with_the_catalogue(self):
        cons = self.dispatch("D-W", "7 kL")
        with self.assertRaises(ApiError) as ctx:
            transport.record_waste_document(
                self.store, self.preparer, consignment_id=cons["id"],
                doc_type="SOME LETTERHEAD")
        self.assertEqual(ctx.exception.code, "UNKNOWN_WASTE_DOCUMENT_TYPE")
        self.assertIn("MANIFEST", ctx.exception.extra["allowed"])

    def test_a_desk_spelling_normalises_onto_the_catalogue(self):
        cons = self.dispatch("D-W", "7 kL")
        out = transport.record_waste_document(
            self.store, self.preparer, consignment_id=cons["id"],
            doc_type="haz_waste_manifest", reference="MAN-2 (fictional)")
        self.assertEqual(out["waste_documents"][0]["doc_type"], "MANIFEST")

    def test_placing_a_movement_in_a_regime_needs_the_determination(self):
        cons = self.dispatch("D-W", "7 kL")
        with self.assertRaises(ApiError) as ctx:
            transport.record_waste_document(
                self.store, self.preparer, consignment_id=cons["id"],
                doc_type="MANIFEST", reference="MAN-3 (fictional)",
                regime=transport.HAZARDOUS)
        self.assertEqual(ctx.exception.code, "WASTE_DETERMINATION_REQUIRED")

    def test_a_challan_cannot_stand_in_for_a_manifest(self):
        self.classified_trip([("AUTHORISATION", "AUTH-1 (fictional)"),
                              ("CHALLAN", "CH-1 (fictional)")])
        recon = self.reconcile()
        trip = recon["trips"][0]
        waste = trip["custody"]["waste"]
        self.assertEqual(waste["missing_types"], ["MANIFEST"])
        self.assertIn("CHALLAN_IS_NOT_A_MANIFEST", waste["codes"])
        self.assertIn("WASTE_RECORDS_MISSING", waste["codes"])
        self.assertFalse(waste["enters_volume_identity"])

    def test_the_full_statutory_set_clears_the_requirement(self):
        self.classified_trip([("AUTHORISATION", "AUTH-1 (fictional)"),
                              ("MANIFEST", "MAN-1 (fictional)")])
        waste = self.reconcile()["trips"][0]["custody"]["waste"]
        self.assertEqual(waste["missing_types"], [])
        self.assertEqual(waste["codes"], [])
        self.assertEqual(waste["required_types"], ["AUTHORISATION", "MANIFEST"])


class TestCustodyLedger(TransportFixture):
    def test_reused_internal_material_is_its_own_state(self):
        self.a17()
        actuals.record_execution_report(
            self.store, self.officer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="INTERNAL_USE",
            started_at="2026-10-08T09:00:00+05:30", quantity_raw="200 L",
            source_ref="REUSE-1 (fictional)", quantity_basis="Meter (fictional)")
        custody = self.reconcile()["custody"]
        self.assertEqual(custody["reused_internally_litres"], "200")
        self.assertEqual(custody["at_source_litres"], "500")
        self.assertEqual(custody["unexplained_litres"], "0")
        self.assertTrue(custody["matches_opening"])

    def test_the_ledger_never_lets_the_site_balance_go_unnoticed(self):
        self.a17()
        recon = self.reconcile()
        self.assertNotIn("NEGATIVE_SITE_BALANCE",
                         [b["code"] for b in recon["blockers"]])
        # A batch whose acceptance exceeds what it holds is refused at the gate,
        # so a negative balance cannot be manufactured by dispatching.
        with self.assertRaises(ApiError) as ctx:
            self.dispatch("D-TOO-MUCH", "12.5 kL")
        self.assertEqual(ctx.exception.code, "OVER_DISPATCH")

    def test_an_unknown_opening_yields_unknown_balance_not_zero(self):
        bare = cases.create_batch(self.store, self.preparer, project_id=self.pid)
        transport.create_consignment(
            self.store, self.preparer, batch_id=bare["id"],
            dispatch_ref="D-BARE", declared_litres_raw="1 kL")
        recon = transport.reconcile_batch(self.store, self.preparer, bare["id"])
        self.assertEqual(recon["status"], "unknown_balance")
        self.assertIsNone(recon["site_balance_litres"])
        self.assertFalse(recon["custody"]["closes"])
        self.assertEqual(recon["blockers"][0]["code"], "OPENING_VOLUME_UNKNOWN")


class TestCloseoutSeesTheSameCustody(TransportFixture):
    def close(self, **kw):
        kw.setdefault("revision_id", self.rev)
        kw.setdefault("tolerance_litres_raw", "500 L")
        kw.setdefault("tolerance_basis_ref", "Demo tolerance basis (fictional)")
        return closeout.create_closeout(self.store, self.officer,
                                        self.batch["id"], **kw)

    def test_an_unproven_acceptance_blocks_complete_closeout(self):
        cons = self.dispatch("D-GATE", "7 kL")
        self.receive(cons, "RCPT-GATE", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL")
        actuals.record_execution_report(
            self.store, self.officer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="RETAINED_OBSERVED",
            started_at="2026-10-08T09:00:00+05:30", quantity_raw="5.2 kL",
            source_ref="RETAINED-52 (fictional)", quantity_basis="Dip (fictional)")
        run = self.close()
        self.assertEqual(run["outcome"], "BLOCKED")
        self.assertIn("DESTINATION_PROOF_MISSING",
                      [b["code"] for b in run["blockers"]])
        transport.record_destination_proof(
            self.store, self.officer, cons["id"], reference="RS-7 (fictional)",
            receipt_ref="RCPT-GATE")
        run = self.close()
        self.assertEqual(run["outcome"], "COMPLETE", run["blockers"])

    def test_rejected_material_without_a_disposition_blocks_closeout(self):
        cons = self.dispatch("D-REJ", "7 kL")
        self.receive(cons, "RCPT-REJ", accepted_litres_raw="6 kL",
                     rejected_litres_raw="1 kL",
                     source="Receiving slip RS-REJ (fictional)")
        actuals.record_execution_report(
            self.store, self.officer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="RETAINED_OBSERVED",
            started_at="2026-10-08T09:00:00+05:30", quantity_raw="6 kL",
            source_ref="RETAINED-6 (fictional)", quantity_basis="Dip (fictional)")
        run = self.close()
        self.assertIn("REJECTION_AWAITING_DISPOSITION",
                      [b["code"] for b in run["blockers"]])

    def test_a_classified_trip_without_its_manifest_blocks_closeout(self):
        cons = self.dispatch("D-W", "7 kL")
        self.receive(cons, "RCPT-W", accepted_litres_raw="7 kL",
                     source="Receiving slip RS-W (fictional)")
        transport.record_waste_document(
            self.store, self.preparer, consignment_id=cons["id"],
            doc_type="CHALLAN", reference="CH-1 (fictional)",
            regime=transport.HAZARDOUS,
            determination_ref="EHS determination EHS-1 (fictional)")
        actuals.record_execution_report(
            self.store, self.officer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="RETAINED_OBSERVED",
            started_at="2026-10-08T09:00:00+05:30", quantity_raw="5 kL",
            source_ref="RETAINED-5 (fictional)", quantity_basis="Dip (fictional)")
        codes = [b["code"] for b in self.close()["blockers"]]
        self.assertIn("WASTE_RECORDS_MISSING", codes)
        self.assertIn("CHALLAN_IS_NOT_A_MANIFEST", codes)


class TestCustodyOfTheReceiptItself(TransportFixture):
    def test_the_receipt_keeps_who_received_it_and_what_was_written_on_it(self):
        cons = self.dispatch("D-7", "7 kL")
        self.receive(cons, "RCPT-7", accepted_litres_raw="6.8 kL",
                     returned_litres_raw="0.2 kL",
                     source="Receiving slip RS-7 (fictional)",
                     observed_at="2026-10-08T10:05:00+05:30",
                     received_by_person=MEERA, received_by_org="ORG-UTIL-DEMO",
                     exceptions_text="Two drums short (fictional)")
        receipt = transport.get_consignment(
            self.store, self.officer, cons["id"])["receipts"][0]
        self.assertEqual(receipt["source"], "Receiving slip RS-7 (fictional)")
        self.assertEqual(receipt["observed_at"], "2026-10-08T04:35:00Z")
        self.assertEqual(receipt["received_by_person"], MEERA)
        self.assertEqual(receipt["exceptions_text"], "Two drums short (fictional)")

    def test_an_unresolvable_receiver_is_refused(self):
        cons = self.dispatch("D-7", "7 kL")
        with self.assertRaises(ApiError) as ctx:
            self.receive(cons, "RCPT-7", accepted_litres_raw="7 kL",
                         received_by_person="PER-GHOST")
        self.assertEqual(ctx.exception.code, "PERSON_UNRESOLVED")

    def test_the_gate_out_keeps_its_challan_custodian_and_destination(self):
        cons = self.dispatch(
            "D-7", "7 kL", challan_ref="CH-77 (fictional)",
            destination_ref="CETP yard (fictional)",
            custodian_person_id=ASHA, custodian_org_id="ORG-EPC-DEMO")
        self.assertEqual(cons["challan_ref"], "CH-77 (fictional)")
        self.assertEqual(cons["destination_ref"], "CETP yard (fictional)")
        self.assertEqual(cons["custodian_person_id"], ASHA)
        self.assertEqual(cons["trip_state"], "dispatched")


if __name__ == "__main__":
    unittest.main()


class TestTheReplayIsReproducible(unittest.TestCase):
    """The command the PR body quotes has to do what the PR body says."""

    def test_the_replay_command_states_the_identity_and_exits_clean(self):
        import contextlib
        import io
        import tempfile
        from app.db import Store

        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = transport._cli(["replay", "--db", f"{tmp}/replay.db"])
            text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("status: reconciled", text)
        self.assertIn("site balance 700 L", text)
        self.assertIn("accepted 11300 L", text)
        self.assertIn("custody ledger: at source 700 L", text)
        self.assertIn("unexplained: 0 L", text)
