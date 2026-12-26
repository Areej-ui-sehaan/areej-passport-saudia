"""PR-11 policy lifecycle + PR-12 checks/exceptions (Iteration 5)."""
import unittest

from app import cases, custody, policies, projects
from app.seed import ASHA, FARAH, MEERA, ROHAN
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store


def rule(code, kind, stage="SUBMISSION", checklist="contractor",
         severity="mandatory", params=None):
    return {"rule_code": code, "evaluator_kind": kind, "stage": stage,
            "checklist": checklist, "severity": severity,
            "clause_ref": f"Test clause {code} (fictional)",
            "required_evidence": "Stored facts (fictional)",
            "reason_text": f"{code} is required.", "resolver": "Preparer",
            "params": params or {},
            "test_cases": [{"name": "boundary", "expected_outcome": "satisfied"},
                           {"name": "unknown input", "expected_outcome": "unknown"}]}


class PolicyFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.officer = actor(self.store, MEERA)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)

    def activate(self, key, rules, creator=None, approver=None):
        creator = creator or self.officer
        approver = approver or self.reviewer
        pol = policies.create_policy_version(
            self.store, creator, policy_key=key, jurisdiction="IN-MH (fictional)",
            instrument_ref="Test instrument (fictional)", rules=rules)
        policies.submit_for_approval(self.store, creator, pol["id"])
        return policies.approve_policy(self.store, approver, pol["id"])

    def make_batch(self, quantity=True):
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        rev = batch["revisions"][0]["id"]
        if quantity:
            cases.set_quantity(self.store, self.preparer, revision_id=rev,
                               raw="12 kL", state="measured",
                               measurement_source="Tank gauge (fictional)")
        return batch, rev

    def resolve_parties(self):
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": "ORG-EPC-DEMO",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})


class TestPolicyLifecycle(PolicyFixture):
    def test_independent_approval_required_and_activation_supersedes(self):
        v1 = self.activate("TEST-POL-1", [rule("QTY", "QUANTITY_PRESENT")])
        self.assertEqual(v1["status"], "active")
        _, rev = self.make_batch()
        run1 = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                   policy_key="TEST-POL-1")
        self.assertEqual(run1["policy_version_id"], v1["id"])
        self.assertTrue(run1["policy_current"])
        # Creator cannot approve their own v2; independent reviewer can.
        draft = policies.create_policy_version(
            self.store, self.officer, policy_key="TEST-POL-1",
            jurisdiction="IN-MH (fictional)",
            instrument_ref="Test instrument (fictional)",
            rules=[rule("QTY", "QUANTITY_PRESENT")])
        policies.submit_for_approval(self.store, self.officer, draft["id"])
        with self.assertRaises(ApiError) as ctx:
            policies.approve_policy(self.store, self.officer, draft["id"])
        self.assertEqual(ctx.exception.code, "INDEPENDENT_APPROVAL_REQUIRED")
        v2 = policies.approve_policy(self.store, self.reviewer, draft["id"])
        # Earlier run retained with its inputs, but no longer current (PR-11).
        self.assertEqual(policies.get_policy(self.store, self.officer, v1["id"])["status"],
                         "superseded")
        stored = policies.get_run(self.store, self.preparer, run1["check_run_id"])
        self.assertEqual(stored["policy_version_id"], v1["id"])
        self.assertFalse(policies.run_is_current(self.store, stored))
        run2 = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                   policy_key="TEST-POL-1")
        self.assertEqual(run2["policy_version_id"], v2["id"])
        self.assertTrue(run2["policy_current"])


class TestChecks(PolicyFixture):
    def test_unknown_mandatory_input_blocks_named_stage(self):
        self.resolve_parties()
        _, rev = self.make_batch(quantity=False)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  stage="SUBMISSION", checklist="contractor")
        self.assertEqual(run["status"], "blocked")
        qty = [r for r in run["results"] if r["rule_code"] == "QTY_PRESENT"][0]
        self.assertEqual(qty["outcome"], "unknown")
        self.assertEqual(qty["source"], "batch_quantities")

    def test_sender_only_custody_blocks_submission(self):
        self.resolve_parties()
        _, rev = self.make_batch()
        sample = custody.create_sample(
            self.store, self.preparer, batch_revision_id=rev,
            collection_actor="Field tech (fictional)",
            source_time="2026-10-07T16:40:00+05:30")
        custody.record_handoff(self.store, self.preparer, sample_id=sample["id"],
                               sender_assertion="dispatched (fictional)")
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  stage="SUBMISSION", checklist="contractor")
        self.assertEqual(run["status"], "blocked")
        cust = [r for r in run["results"] if r["rule_code"] == "CUSTODY_COMPLETE"][0]
        self.assertEqual(cust["outcome"], "unknown")

    def test_missing_policy_blocks_with_prd_wording(self):
        _, rev = self.make_batch()
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="NO-SUCH-POLICY")
        self.assertEqual(run["status"], "blocked")
        self.assertIn("Review blocked. Confirm the applicable requirements "
                      "with the authority.", run["results"][0]["rationale"])

    def test_authorised_exception_satisfies_but_prohibition_cannot_be_excepted(self):
        self.activate("TEST-EXC", [rule("QTY", "QUANTITY_PRESENT")])
        _, rev = self.make_batch(quantity=False)
        blocked = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                      policy_key="TEST-EXC")
        self.assertEqual(blocked["status"], "blocked")
        policies.record_exception(self.store, self.officer, revision_id=rev,
                                  rule_code="QTY", reason="Gauge outage (fictional)",
                                  basis_ref="Demo waiver (fictional)")
        passed = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                     policy_key="TEST-EXC")
        self.assertEqual(passed["status"], "pass")
        self.assertTrue(passed["results"][0]["excepted"])

        self.activate("TEST-PROHIB", [rule("QTY", "QUANTITY_PRESENT",
                                           severity="prohibition")])
        _, rev2 = self.make_batch(quantity=False)
        policies.record_exception(self.store, self.officer, revision_id=rev2,
                                  rule_code="QTY", reason="Attempted override",
                                  basis_ref="Demo waiver (fictional)")
        still = policies.run_checks(self.store, self.preparer, revision_id=rev2,
                                    policy_key="TEST-PROHIB")
        self.assertEqual(still["status"], "blocked")
        self.assertFalse(still["results"][0].get("excepted"))

    def test_inapplicable_rule_requires_basis_and_does_not_block(self):
        self.activate("TEST-INAPP", [
            rule("ROUTE_X", "ROUTE_ASSESSMENT", stage="SUBMISSION",
                 checklist="contractor",
                 params={"applies_route": "OTHER_ROUTE",
                         "applicability_basis": "Scoped demo basis (fictional)"})])
        _, rev = self.make_batch()
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-INAPP", route="INDUSTRIAL_NETWORK")
        self.assertEqual(run["status"], "pass")
        self.assertEqual(run["results"][0]["outcome"], "inapplicable")

    def test_coverage_stage_seeded_route_stays_unknown(self):
        # Seeded A15 assessment is REVIEW_REQUIRED -> COVERAGE unknown (PR-34 tie-in).
        _, rev = self.make_batch()
        run = policies.run_checks(self.store, self.reviewer, revision_id=rev,
                                  stage="COVERAGE", checklist="utility")
        self.assertEqual(run["status"], "blocked")
        route = [r for r in run["results"] if r["rule_code"] == "ROUTE_RECORDED"][0]
        self.assertEqual(route["outcome"], "unknown")
        self.assertTrue(self.store.verify_chain())


if __name__ == "__main__":
    unittest.main()
