"""PR-66: the smallest sale, rebuilt from the client's redacted copies (Delivery Plan §03).

§03's acceptance sentence, turned into refusals:

> Rebuild one phase's trail from the client's redacted copies. Success criteria agreed in
> advance. Four deliverables. An outside reviewer identifies the revision, the receiving party
> and the quantity unaided.

So the tests are mostly about what the product will **not** accept: a criterion dated after the
work started, a fifth deliverable, a movement with no quantity, a redaction nobody disclosed, a
reviewer from the selling side, a reading that does not match the copies, and a disagreement
between two copies closed by anything other than a later copy of the same document.
"""
import unittest

from app import smallest_sale
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture


class SaleFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.outsider = actor(self.store, MEERA)

    def phase(self, **kw):
        body = dict(label="Phase 1 (fictional)",
                    scope="Six cases at one CETP, one month (fictional)",
                    client_ref="CETP operator (fictional)", agreed_on="2026-12-01",
                    started_on="2026-12-05", opening_quantity_raw=40000, unit="litres",
                    stated_closing_quantity_raw=46000)
        body.update(kw)
        out = smallest_sale.open_phase(self.store, self.admin, **body)
        return out["phase"]

    def criterion(self, phase, **kw):
        body = dict(criterion_ref="C1", statement="Six cases accepted",
                    satisfied_when="Six signed acceptances, one per case",
                    agreed_on="2026-12-01", agreed_with="CETP operator (fictional)",
                    basis_ref="Offer rev C (fictional)")
        body.update(kw)
        return smallest_sale.record_criterion(self.store, self.admin, phase["id"], **body)

    def deliverables(self, phase):
        for kind in smallest_sale.DELIVERABLE_KINDS:
            smallest_sale.record_deliverable(
                self.store, self.admin, phase["id"], deliverable_ref=f"D-{kind}", kind=kind,
                what=f"{kind} (fictional)", due_on="2026-12-20")

    def copy(self, phase, **kw):
        body = dict(copy_ref="C-99", document_ref="DOC-99", doc_kind="OTHER",
                    revision_label="C", document_date="2026-12-10",
                    source_ref="Client email (fictional)")
        body.update(kw)
        return smallest_sale.record_copy(self.store, self.admin, phase["id"], **body)

    def full_trail(self, phase):
        """The four deliverables and the five copies a readable phase needs."""
        self.deliverables(phase)
        self.copy(phase, copy_ref="C-01", document_ref="OFFER-01", doc_kind="SIGNED_OFFER",
                  document_date="2026-12-01", issued_by="Us (fictional)",
                  received_by="CETP operator (fictional)", direction="OPENING",
                  quantity_raw=40000, redacted=True, redactions=["COMMERCIAL_TERMS"])
        self.copy(phase, copy_ref="C-02", document_ref="MOV-1208", doc_kind="MOVEMENT_RECORD",
                  document_date="2026-12-08", direction="IN", quantity_raw=12000,
                  received_by="CETP operator (fictional)")
        self.copy(phase, copy_ref="C-03", document_ref="MOV-1212", doc_kind="MOVEMENT_RECORD",
                  document_date="2026-12-12", direction="OUT", quantity_raw=6000,
                  received_by="CETP operator (fictional)")
        self.copy(phase, copy_ref="C-05", document_ref="RCV-1209", doc_kind="RECEIVING_RECORD",
                  document_date="2026-12-09", received_by="CETP operator (fictional)",
                  redacted=True, redactions=["PERSON_NAME"])
        self.copy(phase, copy_ref="C-06", document_ref="ACC-1220", doc_kind="ACCEPTANCE_RECORD",
                  document_date="2026-12-20", received_by="CETP operator (fictional)")
        return phase

    def review(self, phase, **kw):
        body = dict(reviewer_ref="R-1 (fictional)",
                    reviewer_org_ref="Outside auditor (fictional)", unaided=True,
                    revision_said="C", receiving_party_said="CETP operator (fictional)",
                    quantity_said="46,000 litres",
                    basis_ref="Blinded read, copies only (fictional)",
                    reviewed_on="2026-12-22")
        body.update(kw)
        return smallest_sale.record_review(self.store, self.admin, phase["id"], **body)

    def report(self, phase):
        return smallest_sale.rebuild_trail(self.store, self.admin, phase["id"])


class TestThePhase(SaleFixture):
    def test_a_phase_records_its_scope_client_and_dates(self):
        out = self.phase()
        self.assertEqual(out["client_ref"], "CETP operator (fictional)")
        self.assertEqual((out["agreed_on"], out["started_on"]), ("2026-12-01", "2026-12-05"))
        self.assertEqual(out["opening_quantity_raw"], 40000)

    def test_a_phase_needs_a_scope(self):
        with self.assertRaises(ApiError) as caught:
            self.phase(scope="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_the_offer_cannot_be_agreed_after_the_work_started(self):
        with self.assertRaises(ApiError) as caught:
            self.phase(agreed_on="2026-12-09")
        self.assertEqual(caught.exception.code, "OFFER_AGREED_AFTER_THE_PHASE_STARTED")
        self.assertEqual(caught.exception.next_actions, ["CORRECT_THE_DATES"])

    def test_a_new_phase_has_no_copies_and_all_four_deliverables_missing(self):
        out = self.report(self.phase())
        self.assertEqual(out["state"], "NO_COPIES_YET")
        self.assertEqual(out["four_deliverables"]["missing"],
                         ["SIGNED_OFFER", "MOVEMENT_RECORD", "RECEIVING_RECORD",
                          "ACCEPTANCE_RECORD"])
        self.assertTrue(out["trail"]["is_a_reconstruction"])

    def test_another_organisations_phase_is_concealed(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.rebuild_trail(self.store, self.outsider, phase["id"])
        self.assertEqual(caught.exception.status, 404)

    def test_records_officers_do_not_rebuild_sales(self):
        records = actor(self.store, KABIR)
        with self.assertRaises(ApiError) as caught:
            smallest_sale.open_phase(self.store, records, label="l", scope="s",
                                     client_ref="c", agreed_on="2026-12-01",
                                     started_on="2026-12-05")
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (403, "OUT_OF_SCOPE"))


class TestTheCriteria(SaleFixture):
    def test_a_criterion_is_recorded_with_its_threshold_and_date(self):
        phase = self.phase()
        out = self.criterion(phase)
        item = out["success_criteria"][0]
        self.assertEqual(item["satisfied_when"], "Six signed acceptances, one per case")
        self.assertTrue(item["agreed_in_advance"])
        self.assertTrue(out["criteria_all_agreed_in_advance"])
        self.assertEqual(item["met"], None)

    def test_a_criterion_written_after_the_work_started_is_refused(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.criterion(phase, agreed_on="2026-12-20")
        self.assertEqual(caught.exception.code, "CRITERIA_NOT_AGREED_IN_ADVANCE")
        self.assertEqual(caught.exception.extra["phase_started_on"], "2026-12-05")
        self.assertIn("AGREE_THE_CRITERIA_BEFORE_THE_WORK", caught.exception.next_actions)

    def test_a_criterion_agreed_on_the_start_date_is_in_advance(self):
        phase = self.phase()
        out = self.criterion(phase, agreed_on="2026-12-05")
        self.assertTrue(out["success_criteria"][0]["agreed_in_advance"])

    def test_a_threshold_nobody_could_measure_is_refused(self):
        phase = self.phase()
        for vague in ("TBD", "satisfactory", "AS AGREED", "Good"):
            with self.assertRaises(ApiError) as caught:
                self.criterion(phase, criterion_ref=f"C-{vague}", satisfied_when=vague)
            self.assertEqual(caught.exception.code, "CRITERION_IS_NOT_MEASURABLE", vague)

    def test_a_criterion_needs_the_agreement_behind_it(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.criterion(phase, basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_criterion_is_recorded_once(self):
        phase = self.phase()
        self.criterion(phase)
        with self.assertRaises(ApiError) as caught:
            self.criterion(phase)
        self.assertEqual(caught.exception.code, "CRITERION_ALREADY_RECORDED")

    def test_an_outcome_needs_its_evidence(self):
        phase = self.phase()
        self.criterion(phase)
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_criterion_outcome(
                self.store, self.admin, phase["id"], "C1", met=True, evidence_ref="",
                on="2026-12-20")
        self.assertEqual(caught.exception.code, "OUTCOME_NEEDS_EVIDENCE")

    def test_an_outcome_cannot_precede_the_phase(self):
        phase = self.phase()
        self.criterion(phase)
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_criterion_outcome(
                self.store, self.admin, phase["id"], "C1", met=True,
                evidence_ref="Acceptance log (fictional)", on="2026-12-02")
        self.assertEqual(caught.exception.code, "OUTCOME_PRECEDES_THE_PHASE")

    def test_a_met_criterion_keeps_its_evidence_and_a_missed_one_is_stated(self):
        phase = self.phase()
        self.criterion(phase)
        self.criterion(phase, criterion_ref="C2", statement="No rejected load",
                       satisfied_when="Zero rejected loads")
        out = smallest_sale.record_criterion_outcome(
            self.store, self.admin, phase["id"], "C1", met=True,
            evidence_ref="Acceptance log (fictional)", on="2026-12-20")
        self.assertEqual(out["success_criteria"][0]["met"], True)
        self.assertEqual(out["success_criteria"][0]["met_evidence_ref"],
                         "Acceptance log (fictional)")
        out = smallest_sale.record_criterion_outcome(
            self.store, self.admin, phase["id"], "C2", met=False,
            evidence_ref="Rejection note (fictional)", on="2026-12-21")
        self.assertEqual(out["success_criteria"][1]["met"], False)
        self.assertEqual(out["unrecorded_outcomes"], [])

    def test_an_outcome_is_recorded_once(self):
        phase = self.phase()
        self.criterion(phase)
        smallest_sale.record_criterion_outcome(
            self.store, self.admin, phase["id"], "C1", met=True,
            evidence_ref="Acceptance log (fictional)", on="2026-12-20")
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_criterion_outcome(
                self.store, self.admin, phase["id"], "C1", met=False,
                evidence_ref="x", on="2026-12-21")
        self.assertEqual(caught.exception.code, "OUTCOME_ALREADY_RECORDED")

    def test_an_unknown_criterion_is_a_concealed_404(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_criterion_outcome(
                self.store, self.admin, phase["id"], "C9", met=True,
                evidence_ref="x", on="2026-12-20")
        self.assertEqual(caught.exception.status, 404)


class TestTheFourDeliverables(SaleFixture):
    def test_the_smallest_sale_has_four(self):
        phase = self.phase()
        self.deliverables(phase)
        out = self.report(phase)
        self.assertEqual(out["four_deliverables"]["counted"], 4)
        self.assertEqual(out["four_deliverables"]["missing"], [])
        self.assertEqual(out["four_deliverables"]["required"],
                         ["SIGNED_OFFER", "MOVEMENT_RECORD", "RECEIVING_RECORD",
                          "ACCEPTANCE_RECORD"])

    def test_a_fifth_deliverable_is_refused(self):
        phase = self.phase()
        self.deliverables(phase)
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_deliverable(
                self.store, self.admin, phase["id"], deliverable_ref="D-EXTRA",
                kind="MOVEMENT_RECORD", what="another one (fictional)")
        self.assertEqual(caught.exception.code, "SMALLEST_SALE_HAS_FOUR_DELIVERABLES")
        self.assertEqual(caught.exception.extra["recorded"],
                         ["ACCEPTANCE_RECORD", "MOVEMENT_RECORD", "RECEIVING_RECORD",
                          "SIGNED_OFFER"])
        self.assertIn("SCOPE_A_SEPARATE_PHASE", caught.exception.next_actions)

    def test_an_unknown_kind_is_refused_with_the_four(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_deliverable(self.store, self.admin, phase["id"],
                                             deliverable_ref="D-X", kind="INVOICE",
                                             what="x (fictional)")
        self.assertEqual(caught.exception.code, "DELIVERABLE_KIND_NOT_RECOGNISED")
        self.assertEqual(caught.exception.extra["allowed"],
                         list(smallest_sale.DELIVERABLE_KINDS))

    def test_a_delivery_before_the_phase_is_refused(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.record_deliverable(
                self.store, self.admin, phase["id"], deliverable_ref="D-1",
                kind="SIGNED_OFFER", what="x (fictional)", delivered_on="2026-12-02")
        self.assertEqual(caught.exception.code, "DELIVERED_BEFORE_THE_PHASE_STARTED")

    def test_a_deliverable_without_its_copy_is_a_named_gap(self):
        phase = self.phase()
        self.deliverables(phase)
        self.copy(phase, copy_ref="C-01", document_ref="OFFER-01", doc_kind="SIGNED_OFFER",
                  document_date="2026-12-01", direction="OPENING", quantity_raw=40000,
                  received_by="CETP operator (fictional)")
        gaps = [item for item in self.report(phase)["trail"]["missing"]
                if item["what"] == "NO_CLIENT_COPY"]
        self.assertEqual([item["kind"] for item in gaps],
                         ["MOVEMENT_RECORD", "RECEIVING_RECORD", "ACCEPTANCE_RECORD"])


class TestTheCopies(SaleFixture):
    def test_a_copy_is_filed_under_the_document_it_is_a_copy_of(self):
        phase = self.phase()
        out = self.copy(phase, copy_ref="C-02", document_ref="MOV-1208",
                        doc_kind="MOVEMENT_RECORD", direction="IN", quantity_raw=12000)
        self.assertEqual(out["trail"]["copies"][0]["document_ref"], "MOV-1208")

    def test_a_copy_needs_its_document_reference(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, document_ref="")
        self.assertEqual(caught.exception.code, "COPY_NEEDS_A_DOCUMENT_REF")

    def test_a_copy_needs_a_revision(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, revision_label="")
        self.assertEqual(caught.exception.code, "COPY_NEEDS_A_REVISION")

    def test_a_copy_needs_its_provenance(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, source_ref="")
        self.assertEqual(caught.exception.code, "COPY_NEEDS_A_SOURCE")

    def test_a_redaction_must_be_disclosed(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, redacted=True)
        self.assertEqual(caught.exception.code, "REDACTION_NOT_DISCLOSED")
        self.assertIn("RECORD_WHAT_WAS_REDACTED", caught.exception.next_actions)

    def test_redactions_without_the_flag_contradict_the_record(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, redactions=["QUANTITY"])
        self.assertEqual(caught.exception.code, "REDACTIONS_WITHOUT_A_REDACTION_FLAG")

    def test_a_redaction_code_is_recognised(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, redacted=True, redactions=["EVERYTHING"])
        self.assertEqual(caught.exception.code, "REDACTION_CODE_NOT_RECOGNISED")
        self.assertIn("QUANTITY", caught.exception.extra["allowed"])

    def test_a_movement_needs_its_quantity(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, direction="IN")
        self.assertEqual(caught.exception.code, "MOVEMENT_NEEDS_A_QUANTITY")

    def test_a_quantity_needs_a_direction(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, direction="NONE", quantity_raw=500)
        self.assertEqual(caught.exception.code, "QUANTITY_WITHOUT_A_DIRECTION")

    def test_a_movement_of_nothing_is_not_a_movement(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, direction="OUT", quantity_raw=0)
        self.assertEqual(caught.exception.code, "QUANTITY_NOT_POSITIVE")

    def test_a_receiving_record_names_who_received_it(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, copy_ref="C-05", document_ref="RCV-1209",
                      doc_kind="RECEIVING_RECORD")
        self.assertEqual(caught.exception.code, "RECEIVING_RECORD_NEEDS_A_PARTY")

    def test_a_copy_is_recorded_once(self):
        phase = self.phase()
        self.copy(phase, copy_ref="C-02", document_ref="MOV-1208", direction="IN",
                  quantity_raw=12000)
        with self.assertRaises(ApiError) as caught:
            self.copy(phase, copy_ref="C-02", document_ref="MOV-1208", direction="IN",
                      quantity_raw=12000)
        self.assertEqual(caught.exception.code, "COPY_ALREADY_RECORDED")


class TestTheTrail(SaleFixture):
    def test_the_balance_is_derived_from_the_copies(self):
        phase = self.full_trail(self.phase())
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["opening_quantity_raw"], 40000)
        self.assertEqual(trail["opening_read_from"], "C-01")
        self.assertEqual(trail["movements"]["in"], 12000)
        self.assertEqual(trail["movements"]["out"], 6000)
        self.assertEqual(trail["closing_quantity_raw"], 46000)
        self.assertEqual(trail["closing_display"], "46,000 litres")
        self.assertTrue(trail["reconciles"])
        self.assertTrue(trail["balance_derivable_from_the_copies"])
        self.assertIn("agrees with the movements", trail["balance_note"])

    def test_the_state_is_a_description_not_a_verdict(self):
        phase = self.full_trail(self.phase())
        report = self.report(phase)
        self.assertEqual(report["state"], "TRAIL_REBUILT")
        self.assertFalse(report["decides"])
        self.assertTrue(report["not_a_purchase_recommendation"])
        self.assertTrue(report["no_verdict_on_the_client"])
        self.assertTrue(report["trail"]["a_copy_is_not_an_original"])

    def test_the_same_document_filed_twice_is_counted_once(self):
        phase = self.full_trail(self.phase())
        self.copy(phase, copy_ref="C-02B", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-08", direction="IN",
                  quantity_raw=12000, received_by="CETP operator (fictional)")
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["movements"]["in"], 12000)
        self.assertEqual(trail["superseded_copies"], 1)
        self.assertEqual(trail["documents_counted"], 5)
        self.assertIn("not counted twice", trail["counting_rule"])

    def test_a_stated_closing_that_disagrees_is_reported_not_resolved(self):
        phase = self.full_trail(self.phase(stated_closing_quantity_raw=52000))
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["closing_quantity_raw"], 46000)
        self.assertEqual(trail["stated_closing_quantity_raw"], 52000)
        self.assertFalse(trail["reconciles"])
        self.assertIn("does not choose", trail["balance_note"])

    def test_the_opening_from_the_copies_wins_over_the_phase_record(self):
        phase = self.full_trail(self.phase(opening_quantity_raw=38000))
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["opening_quantity_raw"], 40000)
        self.assertEqual(trail["opening_on_the_copies_raw"], 40000)
        gap = [item for item in trail["missing"]
               if item["what"] == "OPENING_QUANTITY_DIFFERS_FROM_THE_COPY"]
        self.assertEqual(gap[0]["on_the_phase"], 38000)
        self.assertEqual(gap[0]["next_action"], "CORRECT_THE_PHASE_RECORD")

    def test_without_an_opening_on_the_copies_there_is_no_derivable_balance(self):
        phase = self.phase()
        self.deliverables(phase)
        self.copy(phase, copy_ref="C-02", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", direction="IN", quantity_raw=12000,
                  received_by="CETP operator (fictional)")
        trail = self.report(phase)["trail"]
        self.assertIsNone(trail["opening_on_the_copies_raw"])
        self.assertEqual(trail["opening_read_from"], "the phase record")
        self.assertFalse(trail["balance_derivable_from_the_copies"])
        self.assertIn("NO_OPENING_QUANTITY_ON_THE_COPIES",
                      [item["what"] for item in trail["missing"]])

    def test_a_redacted_quantity_hides_the_balance(self):
        phase = self.phase()
        self.deliverables(phase)
        self.copy(phase, copy_ref="C-01", document_ref="OFFER-01", doc_kind="SIGNED_OFFER",
                  document_date="2026-12-01", direction="OPENING", quantity_raw=40000,
                  received_by="CETP operator (fictional)")
        self.copy(phase, copy_ref="C-02", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", direction="IN", quantity_raw=12000,
                  received_by="CETP operator (fictional)", redacted=True,
                  redactions=["QUANTITY", "PERSON_NAME"])
        trail = self.report(phase)["trail"]
        self.assertFalse(trail["reliable"])
        self.assertFalse(trail["balance_derivable_from_the_copies"])
        self.assertIn("REDACTION_HIDES_A_NEEDED_FIELD",
                      [item["what"] for item in trail["missing"]])
        self.assertIn("MOVEMENT_QUANTITY_IS_REDACTED",
                      [item["what"] for item in trail["missing"]])

    def test_personal_name_redactions_are_not_a_gap(self):
        phase = self.full_trail(self.phase())
        trail = self.report(phase)["trail"]
        hidden = [item for item in trail["missing"]
                  if item["what"] == "REDACTION_HIDES_A_NEEDED_FIELD"]
        self.assertEqual(hidden, [])
        self.assertTrue(trail["balance_derivable_from_the_copies"])

    def test_an_illegible_movement_is_a_gap(self):
        phase = self.full_trail(self.phase())
        self.copy(phase, copy_ref="C-09", document_ref="MOV-1218",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-18", direction="IN",
                  quantity_raw=900, received_by="CETP operator (fictional)", legible=False)
        trail = self.report(phase)["trail"]
        self.assertIn("COPY_NOT_LEGIBLE", [item["what"] for item in trail["missing"]])
        self.assertFalse(trail["balance_derivable_from_the_copies"])

    def test_the_revision_is_the_offer_revision_not_the_newest_copy(self):
        phase = self.full_trail(self.phase())
        self.copy(phase, copy_ref="C-10", document_ref="MOV-1222",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-22", direction="IN",
                  quantity_raw=500, received_by="CETP operator (fictional)",
                  revision_label="D")
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["revision_the_trail_stands_at"], "C")
        self.assertEqual(trail["revision_read_from"], "C-01")

    def test_the_receiving_party_comes_from_the_receiving_record(self):
        phase = self.full_trail(self.phase())
        trail = self.report(phase)["trail"]
        self.assertEqual(trail["receiving_party_on_the_record"], "CETP operator (fictional)")
        self.assertEqual(trail["receiving_party_read_from"], "C-05")


class TestTheConflicts(SaleFixture):
    def conflict_phase(self):
        phase = self.full_trail(self.phase())
        # the same movement note, re-sent with a different quantity
        self.copy(phase, copy_ref="C-07", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-09", direction="IN",
                  quantity_raw=11000, received_by="CETP operator (fictional)")
        return phase

    def test_two_copies_of_one_document_disagreeing_are_kept_and_named(self):
        trail = self.report(self.conflict_phase())["trail"]
        conflicts = [item for item in trail["conflicts"] if item["is_open"]]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["key"], "MOVEMENT_RECORD:mov-1208")
        self.assertEqual(conflicts[0]["dimension"], "quantity_raw")
        self.assertEqual({value["value"] for value in conflicts[0]["values"]},
                         {12000, 11000})
        self.assertIn("never by editing either side", conflicts[0]["means"])
        self.assertFalse(trail["reliable"])

    def test_different_documents_on_one_revision_are_not_a_conflict(self):
        trail = self.report(self.full_trail(self.phase()))["trail"]
        self.assertEqual(trail["conflicts"], [])

    def test_a_conflict_is_closed_only_by_a_later_copy_of_the_same_document(self):
        phase = self.conflict_phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                         "MOVEMENT_RECORD:mov-1208",
                                         later_copy_ref="C-06",
                                         basis_ref="The acceptance settles it (fictional)")
        self.assertEqual(caught.exception.code, "CLOSING_COPY_IS_A_DIFFERENT_DOCUMENT")

    def test_a_copy_that_is_not_later_cannot_close_a_conflict(self):
        phase = self.conflict_phase()
        self.copy(phase, copy_ref="C-08", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-08", direction="IN",
                  quantity_raw=12000, received_by="CETP operator (fictional)")
        with self.assertRaises(ApiError) as caught:
            smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                         "MOVEMENT_RECORD:mov-1208",
                                         later_copy_ref="C-08", basis_ref="x")
        self.assertEqual(caught.exception.code, "LATER_DOCUMENT_IS_NOT_LATER")

    def test_closing_a_conflict_names_a_reason(self):
        phase = self.conflict_phase()
        self.copy(phase, copy_ref="C-08", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-15", direction="IN",
                  quantity_raw=12000, received_by="CETP operator (fictional)",
                  revision_label="C")
        with self.assertRaises(ApiError) as caught:
            smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                         "MOVEMENT_RECORD:mov-1208",
                                         later_copy_ref="C-08", basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_closing_a_conflict_uses_the_later_copy_and_keeps_the_earlier(self):
        phase = self.conflict_phase()
        self.copy(phase, copy_ref="C-08", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-15", direction="IN",
                  quantity_raw=12000, received_by="CETP operator (fictional)",
                  revision_label="C")
        out = smallest_sale.close_conflict(
            self.store, self.admin, phase["id"], "MOVEMENT_RECORD:mov-1208",
            later_copy_ref="C-08", basis_ref="Re-issued note (fictional)")
        trail = out["trail"]
        self.assertEqual(trail["open_conflict_count"], 0)
        self.assertEqual(trail["closing_quantity_raw"], 46000)
        self.assertTrue(trail["reconciles"])
        closed = [item for item in trail["conflicts"] if not item["is_open"]][0]
        self.assertEqual(closed["closed_by"]["later_copy_ref"], "C-08")
        self.assertEqual(len(trail["copies"]), 7)

    def test_a_conflict_is_closed_once(self):
        phase = self.conflict_phase()
        self.copy(phase, copy_ref="C-08", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-15", direction="IN",
                  quantity_raw=12000, received_by="CETP operator (fictional)")
        smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                     "MOVEMENT_RECORD:mov-1208", later_copy_ref="C-08",
                                     basis_ref="Re-issued note (fictional)")
        with self.assertRaises(ApiError) as caught:
            smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                         "MOVEMENT_RECORD:mov-1208",
                                         later_copy_ref="C-08", basis_ref="again")
        self.assertEqual(caught.exception.code, "CONFLICT_ALREADY_CLOSED")

    def test_an_unknown_conflict_is_a_concealed_404(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            smallest_sale.close_conflict(self.store, self.admin, phase["id"],
                                         "MOVEMENT_RECORD:nope",
                                         later_copy_ref="C-01", basis_ref="x")
        self.assertEqual(caught.exception.status, 404)


class TestTheOutsideReviewer(SaleFixture):
    def test_a_reviewer_who_reads_the_copies_unaided_settles_the_phase(self):
        phase = self.full_trail(self.phase())
        out = self.review(phase)
        self.assertTrue(out["independently_readable"])
        self.assertEqual(out["review"]["outcome"], "INDEPENDENTLY_READABLE")
        self.assertEqual(out["state"], "TRAIL_REBUILT_AND_INDEPENDENTLY_READ")
        self.assertEqual(out["review"]["reviewer_ref"], "R-1 (fictional)")
        self.assertIn("their own words", out["review"]["means"].lower())

    def test_the_reading_is_normalised_before_it_is_compared(self):
        phase = self.full_trail(self.phase())
        out = self.review(phase, revision_said=" c ", quantity_said="46,000 litres",
                          receiving_party_said="CETP  operator   (fictional)")
        self.assertTrue(out["independently_readable"])

    def test_a_colleague_is_not_an_outside_reviewer(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, from_the_selling_organisation=True)
        self.assertEqual(caught.exception.code, "REVIEW_IS_NOT_INDEPENDENT")
        self.assertIn("FIND_A_REVIEWER_OUTSIDE_THE_SELLING_ORGANISATION",
                      caught.exception.next_actions)

    def test_a_helped_review_reviews_the_help(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, unaided=False)
        self.assertEqual(caught.exception.code, "REVIEW_WAS_NOT_UNAIDED")
        self.assertIn("HAND_OVER_THE_COPIES_AND_NOTHING_ELSE", caught.exception.next_actions)

    def test_a_review_needs_a_basis(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, basis_ref="")
        self.assertEqual(caught.exception.code, "REVIEW_NEEDS_A_BASIS")

    def test_a_review_needs_copies_to_read(self):
        phase = self.phase()
        with self.assertRaises(ApiError) as caught:
            self.review(phase)
        self.assertEqual(caught.exception.code, "NOTHING_TO_READ")

    def test_a_review_cannot_predate_the_copies(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, reviewed_on="2026-12-10")
        self.assertEqual(caught.exception.code, "REVIEW_PRECEDES_THE_COPIES")
        self.assertEqual(caught.exception.extra["latest_copy_date"], "2026-12-20")

    def test_a_wrong_reading_names_the_question(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, revision_said="B", quantity_said="52,000")
        self.assertEqual(caught.exception.code, "INDEX_IS_NOT_INDEPENDENTLY_READABLE")
        questions = {item["question"] for item in caught.exception.extra["mismatched"]}
        self.assertEqual(questions, {"revision", "quantity"})
        self.assertEqual(caught.exception.extra["what_the_copies_say"]["revision"], "C")
        self.assertIn("MAKE_THE_COPIES_READABLE_ON_THEIR_OWN",
                      caught.exception.next_actions)

    def test_a_reviewer_who_could_not_tell_says_so(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError) as caught:
            self.review(phase, quantity_said="")
        self.assertEqual(caught.exception.extra["could_not_tell"], ["quantity"])
        self.assertEqual(caught.exception.code, "INDEX_IS_NOT_INDEPENDENTLY_READABLE")

    def test_an_open_conflict_cannot_be_read_at_all(self):
        phase = self.full_trail(self.phase())
        self.copy(phase, copy_ref="C-07", document_ref="MOV-1208",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-09", direction="IN",
                  quantity_raw=11000, received_by="CETP operator (fictional)")
        with self.assertRaises(ApiError) as caught:
            self.review(phase)
        self.assertEqual(caught.exception.code, "TRAIL_HAS_OPEN_CONFLICTS")
        self.assertEqual(caught.exception.extra["open_conflicts"][0]["document_ref"],
                         "MOV-1208")

    def test_a_hidden_quantity_cannot_be_read(self):
        phase = self.phase()
        self.deliverables(phase)
        self.copy(phase, copy_ref="C-01", document_ref="OFFER-01", doc_kind="SIGNED_OFFER",
                  document_date="2026-12-01", direction="OPENING", quantity_raw=40000,
                  received_by="CETP operator (fictional)")
        self.copy(phase, copy_ref="C-03", document_ref="MOV-1212",
                  doc_kind="MOVEMENT_RECORD", document_date="2026-12-12", direction="OUT",
                  quantity_raw=6000, received_by="CETP operator (fictional)",
                  redacted=True, redactions=["QUANTITY"])
        with self.assertRaises(ApiError) as caught:
            self.review(phase)
        self.assertEqual(caught.exception.code, "TRAIL_IS_NOT_RELIABLE_ENOUGH_TO_READ")
        self.assertIn("MOVEMENT_QUANTITY_IS_REDACTED",
                      [gap["what"] for gap in caught.exception.extra["gaps"]])

    def test_a_refused_review_is_not_recorded(self):
        phase = self.full_trail(self.phase())
        with self.assertRaises(ApiError):
            self.review(phase, revision_said="B")
        out = self.report(phase)
        self.assertIsNone(out["review"])
        self.assertFalse(out["independently_readable"])
        self.assertEqual(out["state"], "TRAIL_REBUILT")


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        status, body = self.call("POST", "/v1/smallest-sales", {
            "label": "Phase 1 (fictional)", "scope": "Six cases (fictional)",
            "client_ref": "CETP operator (fictional)", "agreed_on": "2026-12-01",
            "started_on": "2026-12-05", "opening_quantity_raw": 40000,
            "stated_closing_quantity_raw": 46000}, token=self.admin)
        self.assertEqual(status, 201, body)
        self.phase = body["phase"]

    def add(self, path, body):
        return self.call("POST", f"/v1/smallest-sales/{self.phase['id']}/{path}", body,
                         token=self.admin)

    def copies(self):
        for body in (
                {"copy_ref": "C-01", "document_ref": "OFFER-01", "doc_kind": "SIGNED_OFFER",
                 "revision_label": "C", "document_date": "2026-12-01",
                 "source_ref": "Client email (fictional)", "direction": "OPENING",
                 "quantity_raw": 40000, "received_by": "CETP operator (fictional)",
                 "redacted": True, "redactions": ["COMMERCIAL_TERMS"]},
                {"copy_ref": "C-02", "document_ref": "MOV-1208", "doc_kind": "MOVEMENT_RECORD",
                 "revision_label": "C", "document_date": "2026-12-08",
                 "source_ref": "Client email (fictional)", "direction": "IN",
                 "quantity_raw": 12000, "received_by": "CETP operator (fictional)"},
                {"copy_ref": "C-03", "document_ref": "MOV-1212", "doc_kind": "MOVEMENT_RECORD",
                 "revision_label": "C", "document_date": "2026-12-12",
                 "source_ref": "Client email (fictional)", "direction": "OUT",
                 "quantity_raw": 6000, "received_by": "CETP operator (fictional)"},
                {"copy_ref": "C-05", "document_ref": "RCV-1209",
                 "doc_kind": "RECEIVING_RECORD", "revision_label": "C",
                 "document_date": "2026-12-09", "source_ref": "Client email (fictional)",
                 "received_by": "CETP operator (fictional)"},
                {"copy_ref": "C-06", "document_ref": "ACC-1220",
                 "doc_kind": "ACCEPTANCE_RECORD", "revision_label": "C",
                 "document_date": "2026-12-20", "source_ref": "Client email (fictional)",
                 "received_by": "CETP operator (fictional)"}):
            status, out = self.add("copies", body)
            self.assertEqual(status, 201, out)

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-69"))

    def test_a_phase_rebuilt_end_to_end_over_http(self):
        self.copies()
        for kind in smallest_sale.DELIVERABLE_KINDS:
            status, out = self.add("deliverables", {
                "deliverable_ref": f"D-{kind}", "kind": kind,
                "what": f"{kind} (fictional)"})
            self.assertEqual(status, 201, out)
        status, trail = self.call(
            "GET", f"/v1/smallest-sales/{self.phase['id']}/trail", token=self.admin)
        self.assertEqual((status, trail["state"]), (200, "TRAIL_REBUILT"), trail)
        self.assertEqual(trail["trail"]["closing_display"], "46,000 litres")
        status, review = self.add("reviews", {
            "reviewer_ref": "R-1 (fictional)", "unaided": True, "revision_said": "C",
            "receiving_party_said": "CETP operator (fictional)",
            "quantity_said": "46,000 litres",
            "basis_ref": "Blinded read (fictional)", "reviewed_on": "2026-12-22"})
        self.assertEqual((status, review["independently_readable"]), (201, True), review)
        status, read = self.call(
            "GET", f"/v1/smallest-sales/{self.phase['id']}/reviews", token=self.admin)
        self.assertEqual((status, read["review"]["outcome"]),
                         (200, "INDEPENDENTLY_READABLE"))

    def test_a_criterion_after_the_fact_is_refused_over_http(self):
        status, body = self.add("criteria", {
            "criterion_ref": "C1", "statement": "Six cases accepted",
            "satisfied_when": "Six signed acceptances", "agreed_on": "2026-12-20",
            "agreed_with": "CETP operator (fictional)", "basis_ref": "offer (fictional)"})
        self.assertEqual((status, body["code"]), (422, "CRITERIA_NOT_AGREED_IN_ADVANCE"))

    def test_a_fifth_deliverable_is_refused_over_http(self):
        for kind in smallest_sale.DELIVERABLE_KINDS:
            self.add("deliverables", {"deliverable_ref": f"D-{kind}", "kind": kind,
                                      "what": "x (fictional)"})
        status, body = self.add("deliverables", {"deliverable_ref": "D-X",
                                                 "kind": "SIGNED_OFFER",
                                                 "what": "fifth (fictional)"})
        self.assertEqual((status, body["code"]),
                         (409, "SMALLEST_SALE_HAS_FOUR_DELIVERABLES"))

    def test_an_undisclosed_redaction_is_refused_over_http(self):
        status, body = self.add("copies", {
            "copy_ref": "C-01", "document_ref": "OFFER-01", "doc_kind": "SIGNED_OFFER",
            "revision_label": "C", "document_date": "2026-12-01",
            "source_ref": "Client email (fictional)", "redacted": True})
        self.assertEqual((status, body["code"]), (422, "REDACTION_NOT_DISCLOSED"))

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", "/v1/smallest-sales")
        self.assertEqual(status, 401)


class TestCommandLine(unittest.TestCase):
    def test_the_command_line_rebuilds_the_trail(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile
        db = tempfile.mktemp(suffix=".db")
        try:
            from app.db import Store
            from app.seed import seed_demo
            target = Store(db)
            seed_demo(target)
            admin = actor(target, FARAH)
            phase = smallest_sale.open_phase(
                target, admin, label="CLI (fictional)", scope="s (fictional)",
                client_ref="CETP operator (fictional)", agreed_on="2026-12-01",
                started_on="2026-12-05", opening_quantity_raw=40000,
                stated_closing_quantity_raw=46000)["phase"]
            for body in (
                    dict(copy_ref="C-01", document_ref="OFFER-01",
                         doc_kind="SIGNED_OFFER", document_date="2026-12-01",
                         direction="OPENING", quantity_raw=40000,
                         received_by="CETP operator (fictional)"),
                    dict(copy_ref="C-02", document_ref="MOV-1208",
                         doc_kind="MOVEMENT_RECORD", document_date="2026-12-08",
                         direction="IN", quantity_raw=12000,
                         received_by="CETP operator (fictional)"),
                    dict(copy_ref="C-03", document_ref="MOV-1212",
                         doc_kind="MOVEMENT_RECORD", document_date="2026-12-12",
                         direction="OUT", quantity_raw=6000,
                         received_by="CETP operator (fictional)")):
                smallest_sale.record_copy(target, admin, phase["id"],
                                          revision_label="C",
                                          source_ref="Client email (fictional)", **body)
            out = subprocess.run(
                [sys.executable, "-m", "app.smallest_sale", "trail", "--db", db, "--json",
                 "--person", FARAH, "--phase", phase["id"]],
                capture_output=True, text=True, env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["trail"]["closing_display"], "46,000 litres")
            self.assertTrue(body["trail"]["reconciles"])
            self.assertIn("TRAIL_", body["state"])
        finally:
            if os.path.exists(db):
                os.remove(db)


if __name__ == "__main__":
    unittest.main()
