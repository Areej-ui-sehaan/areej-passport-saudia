"""PR-07 / Declaration audit tests (PRD §04 PR-07 row + field contract).

Acceptance under test:
* each additive captured with product, supplier, versioned SDS, amount+unit,
  source and completeness assertion;
* unknown components remain visible and block;
* a restricted disclosure cannot satisfy a required check when the
  authorised reviewer lacks access - and access is derived server-side
  from the actor's grants, never from a client-supplied flag;
* an empty declaration list needs an explicit declaration of none;
* status coherence: restricted requires a reference, disclosed requires
  an assertion; duplicate entries are refused.
"""
import unittest

from app import cases, policies, projects, submissions
from app.errors import ApiError
from app.seed import ASHA, FARAH, MEERA, ROHAN
from tests.support import actor, project_id, seeded_store


def _rule(code, kind, stage="SUBMISSION", checklist="shared"):
    return {"rule_code": code, "evaluator_kind": kind, "stage": stage,
            "checklist": checklist, "severity": "mandatory",
            "clause_ref": f"Test clause {code} (fictional)",
            "required_evidence": "Stored declarations (fictional)",
            "reason_text": f"{code} is required.", "resolver": "Preparer",
            "params": {},
            "test_cases": [{"name": "boundary", "expected_outcome": "satisfied"},
                           {"name": "unknown input", "expected_outcome": "unknown"}]}


class DeclarationFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        self.rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")

    def add(self, **kw):
        return cases.add_declaration(self.store, self.preparer,
                                     revision_id=self.rev, **kw)

    def activate_declaration_policy(self):
        pol = policies.create_policy_version(
            self.store, self.officer, policy_key="TEST-PR07:DECL",
            jurisdiction="IN-MH (fictional)", instrument_ref="Test (fictional)",
            event_class="COMMISSIONING_DISCHARGE",
            rules=[_rule("DECLARATIONS_COMPLETE", "DECLARATIONS_COMPLETE")])
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        return policies.approve_policy(self.store, self.reviewer, pol["id"])

    def resolve_parties(self):
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": "ORG-EPC-DEMO",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})


class TestNoneAssertion(DeclarationFixture):
    def test_empty_list_is_incomplete_until_none_is_declared(self):
        comp = cases.declaration_completeness(self.store, self.rev)
        self.assertFalse(comp["complete"])
        self.assertEqual(comp["blockers"][0]["code"],
                         "MISSING_DECLARATION_ASSERTION")
        row = cases.set_declaration_assertion(
            self.store, self.preparer, revision_id=self.rev, assertion="none",
            basis="no additives used in commissioning loop (fictional)")
        self.assertEqual(row["assertion"], "none")
        self.assertEqual(row["asserted_by_person"], ASHA)
        comp = cases.declaration_completeness(self.store, self.rev)
        self.assertTrue(comp["complete"])
        self.assertEqual(comp["assertion"]["assertion"], "none")
        rev = cases.get_revision(self.store, self.preparer, self.rev)
        self.assertEqual(rev["declaration_assertion"]["assertion"], "none")

    def test_none_assertion_contradicted_by_entries(self):
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        self.add(additive_name="Inhibitor X")
        comp = cases.declaration_completeness(self.store, self.rev)
        self.assertFalse(comp["complete"])
        self.assertIn("DECLARATION_ASSERTION_CONTRADICTED",
                      [b["code"] for b in comp["blockers"]])
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="complete")
        self.assertTrue(cases.declaration_completeness(self.store, self.rev)["complete"])

    def test_invalid_assertion_value_refused(self):
        with self.assertRaises(ApiError):
            cases.set_declaration_assertion(self.store, self.preparer,
                                            revision_id=self.rev, assertion="maybe")


class TestCaptureCoherence(DeclarationFixture):
    def test_restricted_requires_reference_disclosed_requires_assertion(self):
        with self.assertRaises(ApiError) as ctx:
            self.add(additive_name="A1", status="restricted")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.add(additive_name="A2", status="disclosed")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.add(additive_name="A3", status="declared", restricted_ref="R-1")
        self.assertEqual(ctx.exception.code, "DECLARATION_STATUS_CONFLICT")

    def test_duplicate_entries_refused_but_distinct_products_allowed(self):
        self.add(additive_name="Inhibitor X", product_id="P-1", supplier="ChemCo")
        for variant in ({"additive_name": "Inhibitor X", "product_id": "P-1",
                         "supplier": "ChemCo"},
                        {"additive_name": " inhibitor x ", "product_id": "p-1",
                         "supplier": "CHEMCO"}):
            with self.assertRaises(ApiError) as ctx:
                self.add(**variant)
            self.assertEqual(ctx.exception.code, "DUPLICATE_DECLARATION")
        out = self.add(additive_name="Inhibitor X", product_id="P-2",
                       supplier="ChemCo")
        self.assertEqual(len(out["declarations"]), 2)

    def test_text_fields_stripped_and_unit_validated(self):
        out = self.add(additive_name="  Inhibitor Y  ", product_id=" P-9 ",
                       supplier=" ChemCo ", sds_version=" SDS-3 ",
                       reported_amount="2", unit="kL")
        d = out["declarations"][0]
        self.assertEqual(d["additive_name"], "Inhibitor Y")
        self.assertEqual(d["product_id"], "P-9")
        self.assertEqual((d["reported_amount"], d["unit"]), ("2000", "KL"))
        with self.assertRaises(ApiError):
            self.add(additive_name="Z", unit="banana")


class TestServerDerivedRestrictedAccess(DeclarationFixture):
    def test_access_derives_from_actor_grants_not_caller_flag(self):
        self.add(additive_name="Proprietary inhibitor", restricted_ref="R-9")
        self.assertFalse(cases.actor_can_access_restricted(
            self.store, self.preparer, self.rev))
        self.assertFalse(cases.actor_can_access_restricted(
            self.store, self.admin, self.rev))
        self.assertTrue(cases.actor_can_access_restricted(
            self.store, self.reviewer, self.rev))
        self.assertTrue(cases.actor_can_access_restricted(
            self.store, self.officer, self.rev))

    def test_policy_gate_utility_view_fails_closed_without_access(self):
        self.activate_declaration_policy()
        self.add(additive_name="Proprietary inhibitor", restricted_ref="R-9")
        # No server-side access for the admin actor: utility evaluation
        # stays unknown even though the entry is properly referenced.
        run = policies.run_checks(self.store, self.admin, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="utility",
                                  event_class="COMMISSIONING_DISCHARGE")
        outcome = {r["rule_code"]: r["outcome"] for r in run["results"]}
        self.assertEqual(outcome["DECLARATIONS_COMPLETE"], "unknown")
        # The authorised reviewer derives access server-side (no flag).
        run = policies.run_checks(self.store, self.reviewer, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="utility",
                                  event_class="COMMISSIONING_DISCHARGE")
        outcome = {r["rule_code"]: r["outcome"] for r in run["results"]}
        self.assertEqual(outcome["DECLARATIONS_COMPLETE"], "satisfied")
        # Contractor pre-flight (seal path) records the restricted entry as
        # declared; reviewer access is still required at review.
        run = policies.run_checks(self.store, self.admin, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="contractor",
                                  event_class="COMMISSIONING_DISCHARGE")
        outcome = {r["rule_code"]: r["outcome"] for r in run["results"]}
        self.assertEqual(outcome["DECLARATIONS_COMPLETE"], "satisfied")


class TestSealingWithDeclarations(DeclarationFixture):
    def test_seal_blocked_until_none_declared_then_seals(self):
        self.resolve_parties()
        with self.assertRaises(ApiError) as ctx:
            submissions.seal_revision(self.store, self.preparer,
                                      revision_id=self.rev,
                                      destination="Utility review desk (fictional)")
        self.assertEqual(ctx.exception.code, "SUBMISSION_BLOCKED")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        sealed = submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev,
            destination="Utility review desk (fictional)")
        self.assertTrue(sealed["manifest_digest"])
        # A sealed revision's assertion is immutable like everything else.
        with self.assertRaises(ApiError) as ctx:
            cases.set_declaration_assertion(self.store, self.preparer,
                                            revision_id=self.rev, assertion="complete")
        self.assertEqual(ctx.exception.code, "REVISION_SEALED")

    def test_seal_with_restricted_entry_records_contractor_view(self):
        self.resolve_parties()
        self.add(additive_name="Proprietary inhibitor", restricted_ref="R-9")
        sealed = submissions.seal_revision(
            self.store, self.preparer, revision_id=self.rev,
            destination="Utility review desk (fictional)")
        self.assertTrue(sealed["manifest_digest"])


if __name__ == "__main__":
    unittest.main()
