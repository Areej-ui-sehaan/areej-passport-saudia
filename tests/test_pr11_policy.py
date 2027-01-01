"""PR-11 policy audit tests (ADR 16): required versioning fields, rule
shape/params validation, retained run inputs, future-effective activation,
bound-respecting currentness, and MFA-gated independent approval."""
import unittest

from app import cases, policies
from app.seed import ASHA, FARAH, MEERA, ROHAN
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests.test_policies import rule
from tests import clock


class Pr11Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)   # policy creator (UTIL)
        self.reviewer = actor(self.store, ROHAN)  # independent approver
        self.pid = project_id(self.store)

    def _create(self, key="TEST-PR11", who=None, rules=None, **kw):
        kw.setdefault("jurisdiction", "IN-MH (fictional)")
        kw.setdefault("instrument_ref", "Test instrument (fictional)")
        return policies.create_policy_version(
            self.store, who or self.officer, policy_key=key,
            rules=rules if rules is not None else [rule("QTY", "QUANTITY_PRESENT")],
            **kw)

    def _activate(self, key="TEST-PR11", rules=None, **kw):
        pol = self._create(key, rules=rules, **kw)
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        return policies.approve_policy(self.store, self.reviewer, pol["id"])

    def _batch_rev(self):
        batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        return rev


class TestRequiredFields(Pr11Fixture):
    def test_jurisdiction_and_instrument_required(self):
        with self.assertRaises(ApiError) as ctx:
            policies.create_policy_version(
                self.store, self.officer, policy_key="T-NOJUR",
                rules=[rule("QTY", "QUANTITY_PRESENT")])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertEqual(ctx.exception.extra["missing_field"], "jurisdiction")
        with self.assertRaises(ApiError) as ctx:
            policies.create_policy_version(
                self.store, self.officer, policy_key="T-NOINST",
                jurisdiction="IN-MH (fictional)",
                rules=[rule("QTY", "QUANTITY_PRESENT")])
        self.assertEqual(ctx.exception.extra["missing_field"], "instrument_ref")

    def test_rule_clause_evidence_resolver_required(self):
        for field in ("clause_ref", "required_evidence", "resolver"):
            with self.subTest(field=field):
                bad = rule("QTY", "QUANTITY_PRESENT")
                bad[field] = ""
                with self.assertRaises(ApiError) as ctx:
                    self._create(key=f"T-NO-{field}", rules=[bad])
                self.assertEqual(ctx.exception.code, "MISSING_BASIS")


class TestRuleShapeAndParams(Pr11Fixture):
    def test_malformed_rule_shapes_refused_422(self):
        cases_bad = [
            ("rules-not-list", "nope"),
            ("rule-not-dict", ["nope"]),
            ("test-case-not-dict", [dict(rule("QTY", "QUANTITY_PRESENT"),
                                         test_cases=["x"])]),
            ("params-not-dict", [dict(rule("QTY", "QUANTITY_PRESENT"),
                                      params=[1, 2])]),
        ]
        for label, rules in cases_bad:
            with self.subTest(label=label):
                with self.assertRaises(ApiError) as ctx:
                    self._create(key=f"T-SHAPE-{label}", rules=rules)
                self.assertEqual(ctx.exception.status, 422)
                self.assertEqual(ctx.exception.code, "POLICY_RULE_INVALID")

    def test_rule_code_normalised_and_case_duplicate_refused(self):
        pol = self._create(key="T-CASE-OK",
                           rules=[rule("qty", "QUANTITY_PRESENT")])
        self.assertEqual(pol["rules"][0]["rule_code"], "QTY")
        with self.assertRaises(ApiError) as ctx:
            self._create(key="T-CASE-DUP", rules=[
                rule("qty", "QUANTITY_PRESENT"), rule("QTY", "QUANTITY_PRESENT")])
        self.assertEqual(ctx.exception.status, 422)

    def test_evaluator_params_typed_at_creation(self):
        bad_params = [
            ("min-litres-str", "QUANTITY_PRESENT", {"min_litres": "abc"}),
            ("min-litres-neg", "QUANTITY_PRESENT", {"min_litres": -5}),
            ("min-litres-bool", "QUANTITY_PRESENT", {"min_litres": True}),
            ("matrix-empty", "EVIDENCE_MANDATORY", {"required_matrix": ""}),
            ("matrix-num", "EVIDENCE_MANDATORY", {"required_matrix": 7}),
            ("field-num", "MANUAL_ATTESTATION", {"attestation_field": 5}),
            ("applies-route-num", "QUANTITY_PRESENT", {"applies_route": 3,
                                                       "applicability_basis": "x"}),
        ]
        for label, kind, params in bad_params:
            with self.subTest(label=label):
                with self.assertRaises(ApiError) as ctx:
                    self._create(key=f"T-PARAM-{label}",
                                 rules=[rule("R1", kind, params=params)])
                self.assertEqual(ctx.exception.code, "POLICY_PARAMS_INVALID")
        ok = self._create(key="T-PARAM-OK", rules=[
            rule("QTY", "QUANTITY_PRESENT", params={"min_litres": 100})])
        self.assertEqual(ok["rules"][0]["params"]["min_litres"], 100)


class TestFutureEffectiveActivation(Pr11Fixture):
    def test_future_v2_keeps_incumbent_until_effective(self):
        v1 = self._activate("T-GAP")
        v2 = self._activate("T-GAP", rules=[rule("QTY2", "QUANTITY_PRESENT")],
                            effective_from=clock.never_day())
        v1_after = policies.get_policy(self.store, self.officer, v1["id"])
        self.assertEqual(v1_after["status"], "active")
        self.assertEqual(v1_after["effective_to"], clock.never_day())
        self.assertEqual(v2["status"], "active")
        now_active = policies.active_policy(self.store, policy_key="T-GAP")
        self.assertEqual(now_active["id"], v1["id"])
        future_active = policies.active_policy(
            self.store, policy_key="T-GAP", as_of=clock.instant(days=clock.YEAR * 101))
        self.assertEqual(future_active["id"], v2["id"])
        rev = self._batch_rev()
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="T-GAP",
                                  as_of=clock.instant(days=clock.YEAR * 101))
        self.assertEqual(run["policy_version_id"], v2["id"])
        self.assertTrue(run["policy_current"])


class TestRetainedInputsAndCurrentness(Pr11Fixture):
    def test_run_retains_inputs_and_exposes_policy_current(self):
        self._activate("T-INPUTS")
        rev = self._batch_rev()
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="T-INPUTS")
        stored = policies.get_run(self.store, self.preparer, run["check_run_id"])
        self.assertIn("inputs", stored)
        self.assertEqual(stored["inputs"]["quantity"]["requested_raw"], "12 kL")
        self.assertIn("custody", stored["inputs"])
        self.assertIn("declaration_assertion", stored["inputs"])
        self.assertTrue(stored["policy_current"])
        # Activating v2 mid-review: earlier run (and its inputs) retained,
        # but no longer current — a fresh evaluation is required.
        self._activate("T-INPUTS", rules=[rule("QTY", "QUANTITY_PRESENT")])
        stored2 = policies.get_run(self.store, self.preparer, run["check_run_id"])
        self.assertFalse(stored2["policy_current"])
        self.assertEqual(stored2["inputs"]["quantity"]["requested_raw"], "12 kL")
        self.assertFalse(policies.run_is_current(self.store, stored2))
        listed = policies.list_runs(self.store, self.preparer, rev)
        old = [r for r in listed if r["id"] == run["check_run_id"]][0]
        self.assertFalse(old["policy_current"])


class TestApprovalGates(Pr11Fixture):
    def test_approval_requires_mfa(self):
        pol = self._create("T-MFA")
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        weak = actor(self.store, ROHAN, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            policies.approve_policy(self.store, weak, pol["id"])
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        done = policies.approve_policy(self.store, self.reviewer, pol["id"])
        self.assertEqual(done["status"], "active")

    def test_creator_still_cannot_approve(self):
        pol = self._create("T-INDEP")
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        with self.assertRaises(ApiError) as ctx:
            policies.approve_policy(self.store, self.officer, pol["id"])
        self.assertEqual(ctx.exception.code, "INDEPENDENT_APPROVAL_REQUIRED")


if __name__ == "__main__":
    unittest.main()
