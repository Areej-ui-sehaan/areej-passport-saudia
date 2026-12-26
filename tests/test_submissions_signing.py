"""PR-13 submission, PR-14 review, PR-15 signing, PR-16 decisions."""
import unittest

from app import cases, projects, reviews, signing, submissions
from app.seed import ASHA, FARAH, ISSUER_ORG, MEERA, NIKHIL, ROHAN, UTIL_ORG
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store


class SubmissionFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.signatory = actor(self.store, NIKHIL)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": "ORG-EPC-DEMO",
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
        # PR-07 (ADR 12): a complete packet now says so explicitly - an
        # empty declaration list needs a declaration of none to seal.
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")

    def seal(self):
        return submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev,
            destination="Utility review desk (fictional)",
            declared_omissions=[{"item": "lab evidence", "reason": "pending (fictional)"}])


class TestSubmission(SubmissionFixture):
    def test_packet_shows_files_omissions_attestation_destination(self):
        packet = submissions.build_packet(
            self.store, self.preparer, self.rev,
            destination="Utility review desk (fictional)",
            declared_omissions=[{"item": "lab evidence"}])
        self.assertEqual(packet["attestation"],
                         "I attest to the submission identified below.")
        self.assertEqual(packet["destination"], "Utility review desk (fictional)")
        self.assertEqual(packet["declared_omissions"], [{"item": "lab evidence"}])
        self.assertIn("manifest_digest", packet)
        self.assertFalse(packet["sealed"])

    def test_seal_idempotent_one_revision_and_immutable(self):
        first = self.seal()
        again = self.seal()
        self.assertEqual(first["id"], again["id"])
        self.assertTrue(again["duplicate"])
        n = self.store.q1("SELECT COUNT(*) AS n FROM submissions WHERE revision_id=?",
                          (self.rev,))["n"]
        self.assertEqual(n, 1)
        with self.assertRaises(ApiError) as ctx:
            cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                               raw="1 kL", state="measured")
        self.assertEqual(ctx.exception.code, "REVISION_SEALED")

    def test_dispatch_receipts_tracked_separately(self):
        sub = self.seal()
        dispatched = submissions.record_dispatch(
            self.store, self.preparer, sub["id"], dispatch_ref="DSP-1 (fictional)")
        self.assertEqual(dispatched["dispatch_status"], "dispatched")
        self.assertEqual(dispatched["reviewer_receipt_status"], "pending")
        self.assertEqual(dispatched["official_receipt_status"], "pending")
        dup = submissions.record_dispatch(
            self.store, self.preparer, sub["id"], dispatch_ref="DSP-1 (fictional)")
        self.assertTrue(dup["duplicate"])
        received = submissions.record_reviewer_receipt(
            self.store, self.reviewer, sub["id"], receipt_ref="RVW-ACK-1 (fictional)")
        self.assertEqual(received["reviewer_receipt_status"], "received")
        # Reviewer receipt must never imply official filing.
        self.assertEqual(received["official_receipt_status"], "pending")
        official = submissions.record_official_receipt(
            self.store, self.officer, sub["id"], official_ref="OFF-REC-1 (fictional)")
        self.assertEqual(official["official_receipt_status"], "received")

    def test_compare_revisions_shows_material_change(self):
        first = self.seal()
        rev2 = cases.add_revision(self.store, self.preparer, batch_id=self.batch["id"],
                                  kind="material", change_reason="qty correction (fictional)")
        cases.set_quantity(self.store, self.preparer, revision_id=rev2["id"],
                           raw="11 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        diff = submissions.compare_revisions(self.store, self.preparer, self.rev, rev2["id"])
        self.assertTrue(diff["changed"])
        areas = {d["area"] for d in diff["diffs"]}
        self.assertIn("quantity", areas)
        self.assertTrue(first["manifest_digest"])


class TestReview(SubmissionFixture):
    def test_question_categories_resolution_and_preparer_view(self):
        # PR-14 audit (ADR 19): the assignee is the reviewer conducting
        # the review; the preparer responds as named next owner.  This
        # supersedes the PR-3 shape (preparer as assignee, reviewer
        # asking) which the audit proved unbound.
        review = reviews.assign_review(self.store, self.admin, revision_id=self.rev,
                                       assignee_person_id=ROHAN)
        with self.assertRaises(ApiError):
            reviews.add_question(self.store, self.reviewer, review_id=review["id"],
                                 category="general", message="?")
        q = reviews.add_question(
            self.store, self.reviewer, review_id=review["id"],
            category="missing_evidence", field_ref="quantity.measurement_source",
            clause_ref="Demo cl. 9 (fictional)", message="Source missing (fictional)",
            next_owner_person_id=ASHA)
        item = q["questions"][0]
        view = reviews.list_questions_for_revision(self.store, self.preparer, self.rev)
        self.assertEqual(view[0]["next_action"], "SUPPLY_EVIDENCE")
        self.assertEqual(view[0]["clause_ref"], "Demo cl. 9 (fictional)")
        done = reviews.resolve_question(
            self.store, self.preparer, question_id=item["id"],
            resolution_text="Gauge log on record (fictional)",
            resolution_evidence_ref="EVD-GAUGE-1")
        resolved = done["questions"][0]
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(resolved["resolved_by_person"], ASHA)
        self.assertIsNotNone(resolved["resolved_at"])
        self.assertEqual(done["status"], "completed")


class TestSigning(SubmissionFixture):
    def test_sign_sealed_revision_once_refusal_and_mismatch(self):
        self.seal()
        chal = signing.create_challenge(self.store, self.signatory, revision_id=self.rev,
                                        intent="SUBMITTER_ATTESTATION")
        self.assertEqual(chal["statement"],
                         "I attest to the submission identified below.")
        self.assertEqual(chal["role_ref"], "contractor_signatory")
        with self.assertRaises(ApiError) as wrong:
            signing.complete_signing(self.store, self.admin, challenge_id=chal["challenge_id"],
                                     challenge_token=chal["challenge_token"])
        self.assertEqual(wrong.exception.code, "SIGNER_MISMATCH")
        sig = signing.complete_signing(
            self.store, self.signatory, challenge_id=chal["challenge_id"],
            challenge_token=chal["challenge_token"],
            provider_name="PilotProvider (fictional)", provider_proof_ref="PROOF-1")
        self.assertEqual(sig["outcome"], "signed")
        with self.assertRaises(ApiError) as reuse:
            signing.complete_signing(self.store, self.signatory,
                                     challenge_id=chal["challenge_id"],
                                     challenge_token=chal["challenge_token"])
        self.assertEqual(reuse.exception.code, "CHALLENGE_ALREADY_USED")
        chal2 = signing.create_challenge(self.store, self.signatory, revision_id=self.rev,
                                         intent="SUBMITTER_ATTESTATION")
        refused = signing.refuse_signing(self.store, self.signatory,
                                         challenge_id=chal2["challenge_id"],
                                         challenge_token=chal2["challenge_token"],
                                         reason="Scope unclear (fictional)")
        self.assertEqual(refused["outcome"], "refused")
        outcomes = [s["outcome"] for s in signing.list_signatures(
            self.store, self.preparer, self.rev)]
        self.assertEqual(sorted(outcomes), ["refused", "signed"])

    def test_stale_tab_rejected_after_successor_and_after_edit(self):
        self.seal()
        chal = signing.create_challenge(self.store, self.signatory, revision_id=self.rev,
                                        intent="SUBMITTER_ATTESTATION")
        rev2 = cases.add_revision(self.store, self.preparer, batch_id=self.batch["id"],
                                  kind="material", change_reason="edit in second tab (fictional)")
        cases.set_quantity(self.store, self.preparer, revision_id=rev2["id"],
                           raw="11 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        with self.assertRaises(ApiError) as ctx:
            signing.complete_signing(self.store, self.signatory,
                                     challenge_id=chal["challenge_id"],
                                     challenge_token=chal["challenge_token"])
        self.assertEqual(ctx.exception.status, 412)
        self.assertEqual(ctx.exception.code, "REVISION_SUPERSEDED")
        self.assertEqual(ctx.exception.extra["current_revision"], 2)

        # ADR 20 supersedes the pre-seal half of this test: challenges
        # bind sealed packets only, so an unsealed successor cannot be
        # challenged at all — same-revision drift is prevented by making
        # the challenge impossible pre-seal, not detected after the fact.
        with self.assertRaises(ApiError) as ctx2:
            signing.create_challenge(self.store, self.signatory,
                                     revision_id=rev2["id"],
                                     intent="SUBMITTER_ATTESTATION")
        self.assertEqual(ctx2.exception.code, "REVISION_NOT_SEALED")

    def test_expired_and_non_mfa_challenges(self):
        self.seal()
        no_mfa = actor(self.store, NIKHIL, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            signing.create_challenge(self.store, no_mfa, revision_id=self.rev,
                                     intent="SUBMITTER_ATTESTATION")
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        chal = signing.create_challenge(self.store, self.signatory, revision_id=self.rev,
                                        intent="SUBMITTER_ATTESTATION")
        # ADR 20: TTLs are server-bounded (1..30), so expiry is induced
        # via the stored row as the clock would, not a negative TTL.
        self.store.conn.execute(
            "UPDATE signing_challenges SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00Z", chal["challenge_id"]))
        self.store.conn.commit()
        with self.assertRaises(ApiError) as expired:
            signing.complete_signing(self.store, self.signatory,
                                     challenge_id=chal["challenge_id"],
                                     challenge_token=chal["challenge_token"])
        self.assertEqual(expired.exception.code, "CHALLENGE_EXPIRED")


class TestDecisions(SubmissionFixture):
    def test_receipt_is_never_authorisation(self):
        sub = self.seal()
        dec = signing.record_decision(self.store, self.reviewer, revision_id=self.rev,
                                      submission_id=sub["id"], intent="RECEIPT",
                                      issuer_org_id=UTIL_ORG)
        self.assertFalse(dec["is_authorisation"])
        self.assertEqual(dec["reliance_status"], "recorded_receipt_only")

    def test_external_authorisation_recorder_issuer_and_conditions(self):
        with self.assertRaises(ApiError) as ctx:
            signing.record_decision(
                self.store, self.preparer, revision_id=self.rev,
                intent="EXTERNAL_AUTHORISATION", issuer_org_id="ORG-EPC-DEMO",
                external_ref="EXT-SELF (fictional)")
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")
        dec = signing.record_decision(
            self.store, self.preparer, revision_id=self.rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            issuer_ref="Order O-2 (fictional)", external_ref="EXT-2 (fictional)",
            point_ref="P-2", quantity_basis="12000 L",
            conditions=[{"code": "RETEST", "description": "Retest (fictional)",
                         "met": False}])
        self.assertEqual(dec["recorder_person_id"], ASHA)
        self.assertEqual(dec["reliance_status"], "blocked_conditions")
        verified = signing.verify_decision(self.store, self.officer, dec["id"])
        self.assertEqual(verified["verification_status"], "verified")
        # Even verified + both parties acting, unmet prerequisite blocks reliance.
        self.assertEqual(verified["reliance_status"], "blocked_conditions")
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":
    unittest.main()
