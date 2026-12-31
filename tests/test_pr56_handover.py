"""PR-56 — the returned handover file (Delivery Plan §01, the other artefact).

§01 asks the first customer to show *an actual commissioning register* (PR-55) and
*a returned handover file*. The second arrives from the other side of the
transaction and speaks about a packet we sent, so these tests are about the three
things that go wrong when such a file is filed:

* it is attached to the wrong packet, or to nothing at all — the file must identify
  its packet, and re-attaching our own manifest is refused as a round trip;
* it is read as a decision — the outcome it claims is stored as a *claim*, beside a
  snapshot of what the register held, and the difference is reported;
* its lines are taken at face value — an artefact the packet never contained is kept
  and refused, and a question the file raises is not written in a reviewer's name.

The receipt stays its own fact (PR-13), so filing a return does not record one
unless the caller supplies the reference the file carries.
"""
from __future__ import annotations

import json
import unittest

from app import (auth, cases, evidence, handover, projects, reviews, signing,
                 status, submissions)
from app.errors import ApiError
from app.seed import (ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, ROHAN,
                      UTIL_ORG)
from tests.support import actor, project_id, seeded_store
from tests.test_http_pr31 import Pr31HttpFixture

DESK = "Utility review desk (fictional)"
DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"
CORE = ("status", "meaning", "reason_codes", "display_mode", "presented_as")


class HandoverFixture(unittest.TestCase):
    """A sealed, dispatched packet with one evidence artefact on it."""

    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)
        self.set_parties()
        self.batch, self.rev, self.evidence_id = self.build_case()
        self.sub = self.dispatch()

    # -- fixture ---------------------------------------------------------
    def set_parties(self):
        for role, org in (("ehs_lead", EPC_ORG), ("consent_holder",
                                                  "ORG-DEV-DEMO")):
            projects.set_party(self.store, self.admin, self.pid, role, {
                "organisation_id": org,
                "legal_name_snapshot": "Konkan Data Estates LLP (fictional)"
                if role == "consent_holder" else "",
                "delegation_ref": DELEGATION})

    def build_case(self, *, seal=True):
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=rev, assertion="none")
        artefact = evidence.record_evidence_file(
            self.store, self.preparer, issuer="Lab (fictional)",
            report_id=f"RPT-{batch['id']}", raw_content=b"certificate body",
            media_type="text/plain", batch_revision_id=rev,
            scan_status="cleared")
        return batch, rev, artefact["id"]

    def dispatch(self):
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=self.rev,
                                        destination=DESK)
        return submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                           dispatch_ref="DSP-1 (fictional)")

    # -- helpers ---------------------------------------------------------
    def manifest_text(self, *rows, evidence_id=None):
        artefact = evidence_id or self.evidence_id
        body = rows or (f"{artefact},accepted,read and accepted",)
        return "\n".join(["artefact,disposition,note", *body]) + "\n"

    def file(self, content=None, **kwargs):
        kwargs.pop("rows", None)  # accepted so call sites can read as data
        kwargs.setdefault("submission_id", self.sub["id"])
        kwargs.setdefault("content",
                          content if content is not None else self.manifest_text())
        kwargs.setdefault("issuer_org_id", UTIL_ORG)
        kwargs.setdefault("claimed_outcome", "accepted")
        kwargs.setdefault("packet_digest_claimed", self.sub["manifest_digest"])
        return handover.record_return(self.store, self.reviewer, **kwargs)

    def refusal(self, content=None, **kwargs):
        with self.assertRaises(ApiError) as caught:
            self.file(content, **kwargs)
        return caught.exception

    def returns(self) -> int:
        return self.store.q1("SELECT COUNT(*) AS c FROM handover_returns")["c"]

    def core_status(self):
        out = status.compute_status(self.store, self.preparer, self.batch["id"])
        return {key: out[key] for key in CORE}


class TheReturnIsFiled(HandoverFixture):
    """The file, its packet, its issuer — and the refusals around them."""

    def test_a_returned_manifest_is_filed_with_its_packet_verified(self):
        out = self.file(issuer_ref="UTL/RET/7", issued_on="2026-12-02",
                        source_name="returned.csv")
        self.assertEqual(out["kind"], "RETURNED_MANIFEST")
        self.assertTrue(out["packet_verified"])
        self.assertEqual(out["packet_digest_actual"], self.sub["manifest_digest"])
        self.assertTrue(out["content_retained"])
        self.assertEqual(out["issuer_ref"], "UTL/RET/7")
        self.assertEqual(out["issued_on"], "2026-12-02")
        self.assertEqual(out["item_counts"]["matched"], 1)

    def test_the_bytes_and_their_digest_are_kept(self):
        from app.util import sha256_hex
        text = self.manifest_text()
        out = self.file(text)
        self.assertEqual(out["content_digest"],
                         sha256_hex(text.encode("utf-8")))
        self.assertEqual(out["content_bytes"], len(text.encode("utf-8")))
        blob = self.store.q1(
            "SELECT content_blob FROM handover_returns WHERE id=?",
            (out["return_id"],))["content_blob"]
        self.assertEqual(bytes(blob).decode("utf-8"), text)

    def test_a_line_naming_an_artefact_the_packet_lacks_is_kept_and_refused(self):
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},accepted,ok",
            "ART-NOT-IN-PACKET,queried,which certificate?"))
        refused = [i for i in out["items"] if i["state"] == "REFUSED"]
        self.assertEqual(len(refused), 1)
        self.assertEqual(refused[0]["artefact_ref"], "ART-NOT-IN-PACKET")
        self.assertEqual([e["code"] for e in refused[0]["errors"]],
                         ["RETURNED_ITEM_NOT_IN_PACKET"])
        self.assertEqual(out["item_counts"]["refused"], 1)
        self.assertEqual(self.returns(), 1)

    def test_a_repeated_line_is_refused_and_names_the_first(self):
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},accepted,ok",
            f"{self.evidence_id},queried,again"))
        errors = out["items"][1]["errors"]
        self.assertEqual(errors[0]["code"], "RETURNED_ITEM_REPEATED")
        self.assertEqual(errors[0]["first_line"], 2)

    def test_an_unknown_disposition_is_refused_with_the_vocabulary(self):
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},filed_somewhere,ok"))
        error = out["items"][0]["errors"][0]
        self.assertEqual(error["code"], "RETURNED_DISPOSITION_UNKNOWN")
        self.assertEqual(error["allowed"], list(handover.DISPOSITIONS))

    def test_the_word_the_file_used_is_kept_beside_the_canonical_one(self):
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},rejected,not to standard"))
        item = out["items"][0]
        self.assertEqual(item["disposition"], "refused")
        self.assertEqual(item["file_disposition"], "rejected")
        self.assertEqual(item["state"], "MATCHED")

    def test_a_manifest_must_name_the_packet_it_answers(self):
        error = self.refusal(packet_digest_claimed=None)
        self.assertEqual(error.code, "RETURNED_PACKET_UNIDENTIFIED")

    def test_a_file_for_another_packet_is_refused_with_both_digests(self):
        error = self.refusal(packet_digest_claimed="0" * 64)
        self.assertEqual(error.code, "RETURNED_FOR_ANOTHER_PACKET")
        self.assertEqual(error.extra["claimed_digest"], "0" * 64)
        self.assertEqual(error.extra["actual_digest"],
                         self.sub["manifest_digest"])
        self.assertEqual(self.returns(), 0)

    def test_the_packet_itself_is_not_a_returned_file(self):
        renderings = (json.dumps(self.sub["manifest"], sort_keys=True),
                      json.dumps(self.sub["manifest"], sort_keys=True, indent=2),
                      json.dumps(self.sub["manifest"], sort_keys=True,
                                 separators=(",", ":")))
        for text in renderings:
            with self.subTest(bytes=len(text)):
                error = self.refusal(text)
                self.assertEqual(error.code,
                                 "RETURNED_FILE_IS_THE_OUTBOUND_PACKET")
                self.assertIn(error.extra["rendering"],
                              {"canonical", "sorted_json", "indented_json"})

    def test_the_submitting_organisation_cannot_issue_the_return(self):
        error = self.refusal(issuer_org_id=EPC_ORG)
        self.assertEqual(error.code, "RETURNED_ISSUER_IS_THE_SUBMITTER")

    def test_an_issuer_that_is_not_an_organisation_is_refused(self):
        error = self.refusal(issuer_org_id="ORG-NOPE")
        self.assertEqual(error.code, "RETURNED_ISSUER_UNKNOWN")

    def test_a_file_cannot_arrive_before_dispatch(self):
        _, rev, artefact = self.build_case()
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=rev, destination=DESK)
        with self.assertRaises(ApiError) as caught:
            handover.record_return(
                self.store, self.reviewer, submission_id=sub["id"],
                content="artefact,disposition,note\n"
                        f"{artefact},accepted,ok\n",
                issuer_org_id=UTIL_ORG, claimed_outcome="accepted",
                packet_digest_claimed=sub["manifest_digest"])
        self.assertEqual(caught.exception.code, "NOT_DISPATCHED")

    def test_the_kind_and_the_claim_are_a_vocabulary_not_free_text(self):
        self.assertEqual(self.refusal(kind="SCAN").code,
                         "RETURNED_KIND_UNKNOWN")
        self.assertEqual(self.refusal(claimed_outcome="fine thanks").code,
                         "RETURNED_CLAIM_UNKNOWN")

    def test_an_empty_or_oversize_or_non_text_file_is_refused(self):
        self.assertEqual(self.refusal("   ").code, "RETURNED_FILE_EMPTY")
        big = "x" * (handover.MAX_BYTES + 1)
        self.assertEqual(self.refusal(big).code, "RETURNED_FILE_TOO_LARGE")
        self.assertEqual(self.refusal(b"artefact,disposition\n\xff,ok\n").code,
                         "RETURNED_FILE_NOT_UTF8")

    def test_a_date_that_is_not_a_calendar_date_is_refused(self):
        error = self.refusal(issued_on="2 Dec 2026")
        self.assertEqual(error.code, "RETURNED_ISSUED_ON_NOT_A_DATE")

    def test_a_manifest_without_its_columns_is_refused(self):
        error = self.refusal("dear sir, please find enclosed\n")
        self.assertEqual(error.code, "RETURNED_MANIFEST_COLUMNS_MISSING")
        self.assertEqual(error.extra["missing"], ["artefact_ref", "disposition"])

    def test_a_covering_letter_is_filed_unverified_and_says_why(self):
        out = self.file(
            "Covering letter UTL/RET/9 (fictional)\nWe reviewed the packet.",
            kind="COVERING_LETTER", claimed_outcome="accepted_with_queries",
            packet_digest_claimed=None, issuer_ref="UTL/RET/9")
        self.assertFalse(out["packet_verified"])
        self.assertEqual(out["unverified_reason"],
                         "the file does not state which packet it answers")
        self.assertEqual(out["item_counts"]["total"], 0)
        self.assertEqual(out["kind"], "COVERING_LETTER")

    def test_unmapped_columns_are_named(self):
        out = self.file(content=(
            "artefact,disposition,note,weather\n"
            f"{self.evidence_id},accepted,ok,humid\n"))
        self.assertEqual(out["unmapped_columns"], ["weather"])


class TheClaimIsNotADecision(HandoverFixture):
    """The claim is stored; the register is consulted; the difference is named."""

    def test_an_accepted_file_does_not_make_an_acceptance(self):
        out = self.file(claimed_outcome="accepted")
        self.assertFalse(out["agrees"])
        self.assertEqual(out["recorded"]["sentence"], "no decision is recorded")
        self.assertEqual(out["differences"][0]["kind"], "claim")
        self.assertEqual(out["differences"][0]["next_action"],
                         "RECORD_THE_DECISION")
        self.assertFalse(out["changes_status"])

    def test_a_refusal_claim_beside_a_refusal_decision_agrees(self):
        signing.record_decision(self.store, self.reviewer, revision_id=self.rev,
                                intent="REFUSAL", issuer_org_id=UTIL_ORG,
                                note="refused at the gate (fictional)")
        out = self.file(claimed_outcome="refused")
        self.assertTrue(out["agrees"])
        self.assertEqual(out["differences"], [])
        self.assertTrue(out["recorded"]["refusal"])

    def test_a_queries_claim_beside_an_open_question_agrees(self):
        review = reviews.assign_review(self.store, self.reviewer,
                                      revision_id=self.rev,
                                      assignee_person_id=MEERA)
        reviews.add_question(
            self.store, actor(self.store, MEERA), review_id=review["id"],
            category="missing_evidence",
            message="Which certificate covers the second fill? (fictional)",
            field_ref=self.evidence_id, clause_ref="Notice clause 7.2 (fictional)",
            next_owner_person_id=ASHA)
        question_id = self.store.q1(
            "SELECT id FROM review_questions WHERE review_id=?",
            (review["id"],))["id"]
        out = self.file(claimed_outcome="accepted_with_queries")
        self.assertTrue(out["agrees"])
        self.assertEqual(out["differences"], [])
        self.assertEqual(out["recorded"]["open_questions"], [question_id])
        self.assertEqual(out["recorded"]["question_field_refs"],
                         [self.evidence_id])

    def test_a_settled_packet_contradicts_a_no_decision_claim(self):
        signing.record_decision(self.store, self.reviewer, revision_id=self.rev,
                                intent="RECEIPT", issuer_org_id=UTIL_ORG,
                                issuer_ref="UTL/RET/3")
        out = self.file(claimed_outcome="no_decision_yet")
        self.assertFalse(out["agrees"])
        self.assertEqual(out["recorded"]["decision_count"], 1)
        self.assertEqual(out["differences"][0]["next_action"],
                         "REVIEW_THE_CLAIM")

    def test_filing_changes_no_status_and_writes_no_decision(self):
        tables = ("decisions", "signatures", "submissions", "review_questions")
        before = {t: self.store.q1(f"SELECT COUNT(*) AS c FROM {t}")["c"]
                  for t in tables}
        status_before = self.core_status()
        self.file(claimed_outcome="accepted")
        for table in tables:
            with self.subTest(table=table):
                self.assertEqual(self.store.q1(
                    f"SELECT COUNT(*) AS c FROM {table}")["c"], before[table])
        self.assertEqual(self.core_status(), status_before)

    def test_a_queried_artefact_without_a_question_is_named_not_invented(self):
        before = self.store.q1(
            "SELECT COUNT(*) AS c FROM review_questions")["c"]
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},queried,which one?"))
        difference = [d for d in out["differences"] if d["kind"] == "item"][0]
        self.assertEqual(difference["next_action"], "RAISE_A_QUESTION")
        self.assertEqual(difference["artefact_ref"], self.evidence_id)
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS c FROM review_questions")["c"], before)

    def test_a_refusal_of_an_authorised_packet_is_a_difference(self):
        signing.record_decision(self.store, self.reviewer, revision_id=self.rev,
                                intent="EXTERNAL_AUTHORISATION",
                                issuer_org_id=ISSUER_ORG,
                                external_ref="UTL/AUTH/1 (fictional)",
                                effective_from="2026-12-01T00:00:00+00:00")
        out = self.file(content=self.manifest_text(
            f"{self.evidence_id},refused,not per the letter"))
        summary = [d for d in out["differences"] if d["kind"] == "items"][0]
        self.assertEqual(summary["next_action"], "REVIEW_THE_REFUSAL")
        self.assertEqual(summary["artefacts"], [self.evidence_id])
        self.assertTrue(out["recorded"]["authorisation"])

    def test_the_register_side_can_be_read_before_a_file_arrives(self):
        snapshot = handover.decision_snapshot(self.store, self.reviewer, self.rev)
        self.assertEqual(snapshot["manifest_digest"],
                         self.sub["manifest_digest"])
        self.assertEqual(snapshot["recorded"]["sentence"],
                         "no decision is recorded")
        self.assertEqual(snapshot["rule"], handover.RULE)


class TheReceiptStaysItsOwnFact(HandoverFixture):
    def test_filing_alone_does_not_record_a_reviewer_receipt(self):
        out = self.file()
        self.assertFalse(out["receipt_recorded"])
        row = self.store.q1("SELECT reviewer_receipt_status FROM submissions "
                            "WHERE id=?", (self.sub["id"],))
        self.assertNotEqual(row["reviewer_receipt_status"], "received")

    def test_a_supplied_reference_records_the_receipt_and_appears_in_the_snapshot(
            self):
        out = self.file(reviewer_receipt_ref="RCV-1 (fictional)")
        self.assertTrue(out["receipt_recorded"])
        self.assertEqual(out["recorded"]["reviewer_receipt_ref"],
                         "RCV-1 (fictional)")
        row = self.store.q1("SELECT * FROM submissions WHERE id=?",
                            (self.sub["id"],))
        self.assertEqual(row["reviewer_receipt_status"], "received")

    def test_a_second_reference_is_the_receipts_own_refusal(self):
        self.file(reviewer_receipt_ref="RCV-1 (fictional)")
        error = self.refusal(self.manifest_text(
            f"{self.evidence_id},queried,follow-up"),
            reviewer_receipt_ref="RCV-2 (fictional)")
        self.assertEqual(error.code, "RECEIPT_ALREADY_RECORDED")
        self.assertEqual(self.returns(), 1)

    def test_a_receipt_before_dispatch_is_refused_before_anything_is_filed(self):
        _, rev, artefact = self.build_case()
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=rev, destination=DESK)
        with self.assertRaises(ApiError) as caught:
            handover.record_return(
                self.store, self.reviewer, submission_id=sub["id"],
                content="artefact,disposition\n" f"{artefact},accepted\n",
                issuer_org_id=UTIL_ORG, claimed_outcome="accepted",
                packet_digest_claimed=sub["manifest_digest"],
                reviewer_receipt_ref="RCV-EARLY")
        self.assertEqual(caught.exception.code, "NOT_DISPATCHED")
        self.assertEqual(self.returns(), 0)


class TheSameBytesAreOneReturn(HandoverFixture):
    def test_a_retry_returns_the_first_filing(self):
        first = self.file()
        again = self.file()
        self.assertFalse(first["duplicate"])
        self.assertTrue(again["duplicate"])
        self.assertEqual(first["return_id"], again["return_id"])
        self.assertEqual(self.returns(), 1)

    def test_a_re_return_after_queries_is_a_second_return(self):
        self.file(content=self.manifest_text(
            f"{self.evidence_id},queried,clarify"))
        second = self.file()
        self.assertEqual(self.returns(), 2)
        listing = handover.list_returns(self.store, self.reviewer,
                                        self.sub["id"])
        self.assertEqual(listing["count"], 2)
        self.assertFalse(second["duplicate"])

    def test_every_filing_appends_to_the_audit_chain(self):
        self.file()
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events ORDER BY seq")]
        self.assertIn("HANDOVER_RETURN_FILED", actions)
        self.assertTrue(self.store.verify_chain())

    def test_a_return_can_be_read_back_and_a_unknown_one_is_concealed(self):
        out = self.file()
        one = handover.get_return(self.store, self.reviewer, out["return_id"])
        self.assertEqual(one["return_id"], out["return_id"])
        with self.assertRaises(ApiError) as caught:
            handover.get_return(self.store, self.reviewer, "HOV-NOPE")
        self.assertEqual(caught.exception.status, 404)

    def test_an_actor_without_the_project_sees_nothing(self):
        out = self.file()
        stranger = auth.Actor(person_id=ROHAN, display_name="Stranger",
                              email="stranger@example", acting_org_id="ORG-NOPE",
                              roles=set(), mfa_verified=True, session_id="test")
        with self.assertRaises(ApiError) as caught:
            handover.get_return(self.store, stranger, out["return_id"])
        self.assertEqual(caught.exception.status, 404)


class TheProjectView(HandoverFixture):
    def test_the_project_lists_its_returns_and_the_packets_still_outstanding(self):
        self.file()
        _, rev, artefact = self.build_case()
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=rev, destination=DESK)
        submissions.record_dispatch(self.store, self.preparer, sub["id"],
                                    dispatch_ref="DSP-2 (fictional)")
        view = handover.project_returns(self.store, self.reviewer, self.pid)
        self.assertEqual(view["count"], 1)
        self.assertEqual([o["submission_id"] for o in view["outstanding"]],
                         [sub["id"]])
        self.assertEqual(view["rule"], handover.RULE)

    def test_a_return_is_counted_against_its_submission(self):
        self.file()
        view = handover.list_returns(self.store, self.reviewer,
                                     self.sub["id"])
        self.assertEqual(view["count"], 1)
        self.assertEqual(view["returns"][0]["submission_id"], self.sub["id"])


class HandoverOverHttp(Pr31HttpFixture):
    def setUp(self):
        super().setUp()
        self.preparer = actor(self.store, ASHA)
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        revision = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=revision,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=revision, assertion="none")
        artefact = evidence.record_evidence_file(
            self.store, self.preparer, issuer="Lab (fictional)",
            report_id=f"RPT-{batch['id']}", raw_content=b"certificate body",
            media_type="text/plain", batch_revision_id=revision,
            scan_status="cleared")
        sub = submissions.seal_revision(self.store, self.preparer,
                                        revision_id=revision, destination=DESK)
        self.sub = submissions.record_dispatch(
            self.store, self.preparer, sub["id"], dispatch_ref="DSP-HTTP")
        self.artefact = artefact["id"]

    def body(self, **overrides):
        body = {"kind": "RETURNED_MANIFEST", "issuer_org_id": UTIL_ORG,
                "claimed_outcome": "accepted",
                "packet_digest_claimed": self.sub["manifest_digest"],
                "source_name": "returned.csv",
                "content": "artefact,disposition,note\n"
                           f"{self.artefact},accepted,ok\n"}
        body.update(overrides)
        return body

    def test_the_file_is_posted_and_read_back(self):
        status_code, filed = self.call(
            "POST", f"/v1/submissions/{self.sub['id']}/returns",
            self.body(), token=self.officer_tok)
        self.assertEqual(status_code, 201, filed)
        self.assertTrue(filed["packet_verified"])
        self.assertEqual(filed["items"][0]["artefact_ref"], self.artefact)
        status_code, listed = self.call(
            "GET", f"/v1/submissions/{self.sub['id']}/returns",
            token=self.officer_tok)
        self.assertEqual((status_code, listed["count"]), (200, 1))
        status_code, one = self.call("GET", f"/v1/returns/{filed['return_id']}",
                                     token=self.officer_tok)
        self.assertEqual((status_code, one["item_counts"]["matched"]), (200, 1))

    def test_reading_is_not_the_action_that_files(self):
        # The records officer may read the project but holds no receipt action:
        # reading a return is a project read, filing one is not.
        filed = self.call("POST", f"/v1/submissions/{self.sub['id']}/returns",
                          self.body(), token=self.officer_tok)[1]
        status_code, read = self.call(
            "GET", f"/v1/projects/{self.pid}/returns", token=self.records_tok)
        self.assertEqual((status_code, read["count"]), (200, 1))
        status_code, one = self.call("GET", f"/v1/returns/{filed['return_id']}",
                                     token=self.records_tok)
        self.assertEqual(status_code, 200, one)
        status_code, body = self.call(
            "POST", f"/v1/submissions/{self.sub['id']}/returns",
            self.body(claimed_outcome="refused"), token=self.records_tok)
        self.assertEqual((status_code, body["code"]), (403, "OUT_OF_SCOPE"))
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS c FROM handover_returns")["c"], 1)

    def test_a_retry_is_200_and_the_same_return(self):
        first = self.call("POST", f"/v1/submissions/{self.sub['id']}/returns",
                          self.body(), token=self.officer_tok)[1]
        status_code, again = self.call(
            "POST", f"/v1/submissions/{self.sub['id']}/returns",
            self.body(), token=self.officer_tok)
        self.assertEqual(status_code, 200, again)
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["return_id"], first["return_id"])

    def test_a_missing_field_and_the_wrong_packet_are_refusals(self):
        status_code, body = self.call(
            "POST", f"/v1/submissions/{self.sub['id']}/returns",
            {"kind": "RETURNED_MANIFEST"}, token=self.officer_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "RETURNED_FIELD_MISSING"))
        status_code, body = self.call(
            "POST", f"/v1/submissions/{self.sub['id']}/returns",
            self.body(packet_digest_claimed="0" * 64), token=self.officer_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "RETURNED_FOR_ANOTHER_PACKET"))

    def test_the_project_view_counts_returns_and_outstanding_packets(self):
        self.call("POST", f"/v1/submissions/{self.sub['id']}/returns",
                  self.body(), token=self.officer_tok)
        status_code, view = self.call("GET", f"/v1/projects/{self.pid}/returns",
                                      token=self.officer_tok)
        self.assertEqual((status_code, view["count"]), (200, 1))
        self.assertEqual(view["outstanding"], [])

    def test_an_unknown_submission_is_concealed(self):
        status_code, body = self.call(
            "POST", "/v1/submissions/SUB-NOPE/returns", self.body(),
            token=self.officer_tok)
        self.assertEqual((status_code, body["code"]), (404, "NOT_FOUND"))

    def test_the_release_marker_is_the_one_the_server_reports(self):
        # PR-68 moved the marker into `app.RELEASE`; the source check follows it
        # and the value check compares the served marker with the constant.
        from app import RELEASE, http_api
        with open(http_api.__file__, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn('"release": RELEASE', text)
        router = http_api.Router(self.store, False)
        _, health = router.health(None, {}, {}, {})
        self.assertEqual(health["release"], RELEASE)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
