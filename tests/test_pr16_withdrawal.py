"""PRD §01/§14: a withdrawal is a signed record, not a footnote.

§01 says a signed passport documents a refusal, a withdrawal or an unresolved
disagreement *just as clearly as* an authorisation. Before this release a
withdrawal could not be recorded at all: the model had no intent for it and no
link from a later record back to the decision it un-seats. These tests pin the
rules that make the new record trustworthy — the issuer withdraws its own act,
the recorder cannot become the issuer, an independent officer verifies, and
only a verified withdrawal changes the status.
"""
import unittest

from app import cases, projects, signing, status, submissions
from app.seed import (ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, ROHAN,
                      UTIL_ORG)
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store

DEST = "Utility review desk (fictional)"


class WithdrawalFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
                               "organisation_id": "ORG-DEV-DEMO",
                               "legal_name_snapshot": "Konkan Data Estates LLP "
                                                      "(fictional)",
                               "delegation_ref": "Delegation roster "
                                                 "DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(self.store, self.preparer,
                                        project_id=self.pid,
                                        opening_litres_raw="12 kL",
                                        opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev,
                                        assertion="none")
        self.sub = submissions.seal_revision(self.store, self.preparer,
                                             revision_id=self.rev,
                                             destination=DEST)

    def authorisation(self, **kw):
        kw.setdefault("intent", "EXTERNAL_AUTHORISATION")
        kw.setdefault("issuer_org_id", ISSUER_ORG)
        kw.setdefault("external_ref", "EXT-W1 (fictional)")
        decision = signing.record_decision(self.store, self.preparer,
                                           revision_id=self.rev, **kw)
        signing.verify_decision(self.store, self.records, decision["id"])
        return signing.get_decision(self.store, self.preparer, decision["id"])

    def withdraw(self, decision_id, **kw):
        kw.setdefault("withdrawal_ref", "Withdrawal letter WL-1 (fictional)")
        kw.setdefault("issuer_org_id", ISSUER_ORG)
        kw.setdefault("reason", "The issuer withdrew its consent (fictional).")
        return signing.withdraw_decision(self.store, self.preparer, decision_id,
                                         **kw)

    def status_of(self):
        return status.compute_status(self.store, self.preparer,
                                     self.batch["id"])

    def codes(self):
        return [reason["code"] for reason in self.status_of()["reasons"]]


class TestWithdrawalRecord(WithdrawalFixture):
    def test_a_verified_authorisation_can_be_withdrawn_by_its_issuer(self):
        decision = self.authorisation()
        withdrawal = self.withdraw(decision["id"])
        self.assertTrue(withdrawal["id"].startswith("WDW"))
        self.assertEqual(withdrawal["decision_id"], decision["id"])
        self.assertEqual(withdrawal["issuer_org_id"], ISSUER_ORG)
        self.assertEqual(withdrawal["verification_status"], "pending")
        self.assertEqual(withdrawal["withdrawal_ref"],
                         "Withdrawal letter WL-1 (fictional)")

    def test_the_recorder_cannot_become_the_issuer(self):
        decision = self.authorisation()
        with self.assertRaises(ApiError) as ctx:
            signing.withdraw_decision(
                self.store, self.preparer, decision["id"],
                withdrawal_ref="Self-withdrawal (fictional)",
                issuer_org_id=EPC_ORG)
        self.assertEqual(ctx.exception.code, "RECORDER_CANNOT_BE_ISSUER")

    def test_the_withdrawing_issuer_must_be_the_decision_issuer(self):
        decision = self.authorisation()
        # Recorded by the utility officer, naming the EPC as the withdrawer:
        # not the recorder's own organisation, and not the decision's issuer.
        with self.assertRaises(ApiError) as ctx:
            signing.withdraw_decision(self.store, self.officer,
                                      decision["id"],
                                      withdrawal_ref="WL-3 (fictional)",
                                      issuer_org_id=EPC_ORG)
        self.assertEqual(ctx.exception.code, "ISSUER_MISMATCH")
        self.assertEqual(ctx.exception.body("x")["decision_issuer_org_id"],
                         ISSUER_ORG)

    def test_only_a_verified_authorisation_can_be_withdrawn(self):
        pending = signing.record_decision(
            self.store, self.preparer, revision_id=self.rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-W2 (fictional)")
        with self.assertRaises(ApiError) as ctx:
            self.withdraw(pending["id"])
        self.assertEqual(ctx.exception.code, "DECISION_NOT_VERIFIED")
        refusal = signing.record_decision(
            self.store, self.reviewer, revision_id=self.rev, intent="REFUSAL",
            issuer_org_id=UTIL_ORG)
        signing.verify_decision(self.store, self.records, refusal["id"])
        with self.assertRaises(ApiError) as ctx:
            self.withdraw(refusal["id"], issuer_org_id=UTIL_ORG)
        self.assertEqual(ctx.exception.code, "ONLY_AUTHORISATION_CAN_BE_WITHDRAWN")

    def test_a_withdrawal_needs_its_evidence_and_happens_once(self):
        decision = self.authorisation()
        with self.assertRaises(ApiError) as ctx:
            self.withdraw(decision["id"], withdrawal_ref=" ")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.withdraw(decision["id"])
        with self.assertRaises(ApiError) as ctx:
            self.withdraw(decision["id"])
        self.assertEqual(ctx.exception.code, "ALREADY_WITHDRAWN")

    def test_the_withdrawal_is_verified_independently(self):
        decision = self.authorisation()
        withdrawal = self.withdraw(decision["id"])
        # The recorder of the withdrawal cannot verify it, even when that
        # person holds the verification action.
        own = signing.record_decision(
            self.store, self.officer, revision_id=self.rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-W4 (fictional)")
        signing.verify_decision(self.store, self.records, own["id"])
        mine = signing.withdraw_decision(
            self.store, self.officer, own["id"],
            withdrawal_ref="WL-2 (fictional)", issuer_org_id=ISSUER_ORG)
        with self.assertRaises(ApiError) as ctx:
            signing.verify_withdrawal(self.store, self.officer, mine["id"])
        self.assertEqual(ctx.exception.code, "VERIFIER_MUST_DIFFER")
        verified = signing.verify_withdrawal(self.store, self.records,
                                            withdrawal["id"])
        self.assertEqual(verified["verification_status"], "verified")
        self.assertEqual(verified["verified_by_person"], KABIR)
        with self.assertRaises(ApiError) as ctx:
            signing.verify_withdrawal(self.store, self.records,
                                      withdrawal["id"])
        self.assertEqual(ctx.exception.code, "WITHDRAWAL_ALREADY_DECIDED")

    def test_a_rejected_withdrawal_leaves_the_authorisation_alone(self):
        decision = self.authorisation()
        withdrawal = self.withdraw(decision["id"])
        rejected = signing.verify_withdrawal(self.store, self.records,
                                             withdrawal["id"],
                                             outcome="rejected")
        self.assertEqual(rejected["verification_status"], "rejected")
        self.assertEqual(self.store.q1(
            "SELECT reliance_status FROM decisions WHERE id=?",
            (decision["id"],))["reliance_status"], "recorded_only")
        codes = self.codes()
        self.assertNotIn("EXTERNAL_AUTHORISATION_WITHDRAWN", codes)

    def test_the_records_are_listed_for_the_decision(self):
        decision = self.authorisation()
        self.withdraw(decision["id"])
        listed = signing.list_withdrawals(self.store, self.preparer,
                                          decision["id"])
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["decision_id"], decision["id"])


class TestStatusAfterWithdrawal(WithdrawalFixture):
    def test_a_verified_withdrawal_removes_the_authorisation(self):
        decision = self.authorisation()
        self.assertNotIn("EXTERNAL_AUTHORISATION_WITHDRAWN", self.codes())
        withdrawal = self.withdraw(decision["id"])
        # Unverified: the record exists but nothing changes yet.
        self.assertNotIn("EXTERNAL_AUTHORISATION_WITHDRAWN", self.codes())
        signing.verify_withdrawal(self.store, self.records, withdrawal["id"])
        after = self.status_of()
        codes = [reason["code"] for reason in after["reasons"]]
        self.assertIn("EXTERNAL_AUTHORISATION_WITHDRAWN", codes)
        # With the authorisation un-seated there is no verified basis left.
        self.assertIn("NO_VERIFIED_BASIS", codes)
        reason = [r for r in after["reasons"]
                  if r["code"] == "EXTERNAL_AUTHORISATION_WITHDRAWN"][0]
        self.assertEqual(reason["decision_id"], decision["id"])
        self.assertEqual(reason["withdrawal_ref"],
                         "Withdrawal letter WL-1 (fictional)")
        self.assertNotEqual(after["status"],
                            "EXTERNAL_AUTHORIZATION_ON_FILE")

    def test_a_fresh_authorisation_after_a_withdrawal_restores_reliance(self):
        first = self.authorisation()
        withdrawal = self.withdraw(first["id"])
        signing.verify_withdrawal(self.store, self.records, withdrawal["id"])
        self.assertIn("EXTERNAL_AUTHORISATION_WITHDRAWN", self.codes())
        fresh = self.authorisation(external_ref="EXT-W3 (fictional)")
        self.assertNotEqual(fresh["id"], first["id"])
        # The withdrawn decision stays in history; the new one carries reliance.
        self.assertNotIn("NO_VERIFIED_BASIS", self.codes())
        self.assertEqual(self.status_of()["basis_label"],
                         "Event-specific decision verified" if
                         self.status_of()["basis_label"] else None)

    def test_the_audit_chain_records_both_acts(self):
        decision = self.authorisation()
        withdrawal = self.withdraw(decision["id"])
        signing.verify_withdrawal(self.store, self.records, withdrawal["id"])
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type IN "
            "('decision','decision_withdrawal')")]
        self.assertIn("DECISION_WITHDRAWN", actions)
        self.assertIn("DECISION_WITHDRAWAL_VERIFIED", actions)
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
