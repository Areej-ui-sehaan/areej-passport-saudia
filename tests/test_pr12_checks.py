"""PR-12 checks audit tests (ADR 17): evaluation precedence, inapplicable
rationale/basis, exception hygiene, evaluator robustness, fail-closed
empty rule sets, and per-rule result shape."""
import unittest

from app import cases, policies
from app.seed import ASHA, MEERA, ROHAN
from app.errors import ApiError
from tests.support import actor, project_id, seeded_store
from tests.test_policies import rule
from tests import clock


class Pr12Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)

    def _activate(self, key, rules):
        pol = policies.create_policy_version(
            self.store, self.officer, policy_key=key,
            jurisdiction="IN-MH (fictional)", instrument_ref="Test (fictional)",
            rules=rules)
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        return policies.approve_policy(self.store, self.reviewer, pol["id"])

    def _batch_rev(self, quantity=False):
        batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        rev = batch["revisions"][0]["id"]
        if quantity:
            cases.set_quantity(self.store, self.preparer, revision_id=rev,
                               raw="12 kL", state="measured",
                               measurement_source="Tank gauge (fictional)")
        return rev


class TestPrecedence(Pr12Fixture):
    def test_prohibition_first_mandatory_info_then_deterministic_advisory_last(self):
        self._activate("TEST-PREC12", [
            rule("AAA_ADV", "MANUAL_ATTESTATION", severity="advisory",
                 params={"attestation_field": "measurement_source"}),
            rule("ZZZ_PROHIB", "PARTIES_READY", severity="prohibition"),
            rule("MMM_MAND", "PARTIES_READY", severity="mandatory"),
            rule("DDD_MAND", "QUANTITY_PRESENT", severity="mandatory",
                 params={"min_litres": 999999}),
        ])
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-PREC12")
        order = [r["rule_code"] for r in run["results"]]
        self.assertEqual(order, ["ZZZ_PROHIB", "MMM_MAND", "DDD_MAND", "AAA_ADV"])
        self.assertEqual([b["rule_code"] for b in run["blockers"]],
                         ["ZZZ_PROHIB", "MMM_MAND", "DDD_MAND"])
        self.assertEqual(run["status"], "blocked")
        # All reasons kept even though the prohibition alone stops evaluation.
        self.assertEqual(len(run["results"]), 4)
        self.assertEqual(run["evaluator_version"], "checks-v2")

    def test_every_result_carries_source_actual_rationale_resolver(self):
        self._activate("TEST-SHAPE12", [
            rule("QTY", "QUANTITY_PRESENT"),
            rule("ADV", "MANUAL_ATTESTATION", severity="advisory",
                 params={"attestation_field": "basis_of_estimate"}),
        ])
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-SHAPE12")
        for r in run["results"]:
            for key in ("source", "actual", "rationale", "resolver",
                        "outcome", "severity", "clause_ref"):
                self.assertIn(key, r)
        # Advisory unknown stays advisory: named in unresolved_advisory,
        # never blocks the stage.
        self.assertEqual(run["status"], "pass")
        self.assertEqual([r["rule_code"] for r in run["unresolved_advisory"]],
                         ["ADV"])


class TestInapplicable(Pr12Fixture):
    def test_rationale_states_scoped_basis(self):
        self._activate("TEST-INAPP12", [
            rule("ROUTE_X", "ROUTE_ASSESSMENT",
                 params={"applies_route": "OTHER_ROUTE",
                         "applicability_basis": "Scoped demo basis (fictional)"})])
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-INAPP12",
                                  route="INDUSTRIAL_NETWORK")
        result = run["results"][0]
        self.assertEqual(result["outcome"], "inapplicable")
        self.assertTrue(result["rationale"].startswith("Not applicable:"))
        self.assertIn("Scoped demo basis (fictional)", result["rationale"])
        self.assertEqual(result["applicability_basis"],
                         "Scoped demo basis (fictional)")
        self.assertEqual(run["status"], "pass")


class TestExceptionHygiene(Pr12Fixture):
    def setUp(self):
        super().setUp()
        self._activate("TEST-EXC12", [rule("QTY", "QUANTITY_PRESENT")])
        self.rev = self._batch_rev(quantity=False)

    def test_expired_exception_refused(self):
        with self.assertRaises(ApiError) as ctx:
            policies.record_exception(
                self.store, self.officer, revision_id=self.rev, rule_code="QTY",
                reason="dead on arrival", basis_ref="Demo waiver (fictional)",
                expires_at="2020-01-01")
        self.assertEqual(ctx.exception.code, "EXCEPTION_ALREADY_EXPIRED")

    def test_basis_ref_required(self):
        with self.assertRaises(ApiError) as ctx:
            policies.record_exception(
                self.store, self.officer, revision_id=self.rev, rule_code="QTY",
                reason="no basis given")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.assertEqual(ctx.exception.extra["missing_field"], "basis_ref")

    def test_unknown_rule_code_refused(self):
        with self.assertRaises(ApiError) as ctx:
            policies.record_exception(
                self.store, self.officer, revision_id=self.rev,
                rule_code="NOPE_RULE", reason="typo rule",
                basis_ref="Demo waiver (fictional)")
        self.assertEqual(ctx.exception.code, "EXCEPTION_RULE_UNKNOWN")

    def test_valid_exception_still_satisfies(self):
        policies.record_exception(
            self.store, self.officer, revision_id=self.rev, rule_code="QTY",
            reason="Gauge outage (fictional)",
            basis_ref="Demo waiver (fictional)", expires_at=clock.never_day())
        run = policies.run_checks(self.store, self.preparer,
                                  revision_id=self.rev, policy_key="TEST-EXC12")
        self.assertEqual(run["status"], "pass")
        self.assertTrue(run["results"][0]["excepted"])


class TestEvaluatorRobustness(Pr12Fixture):
    def test_legacy_corrupt_min_litres_blocks_not_crashes(self):
        pol = self._activate("TEST-LEGACY12", [
            rule("QTY", "QUANTITY_PRESENT", params={"min_litres": 5})])
        self.store.conn.execute(
            "UPDATE policy_rules SET params_json='{\"min_litres\": \"abc\"}' "
            "WHERE policy_version_id=?", (pol["id"],))
        self.store.conn.commit()
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-LEGACY12")
        self.assertEqual(run["results"][0]["outcome"], "unknown")
        self.assertIn("incompatible", run["results"][0]["rationale"].lower())
        self.assertEqual(run["status"], "blocked")


class TestFailClosedEmptyRuleSet(Pr12Fixture):
    def test_policy_without_stage_rules_blocks(self):
        self._activate("TEST-EMPTY12", [
            rule("ROUTE_COV", "ROUTE_ASSESSMENT", stage="COVERAGE",
                 checklist="utility")])
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-EMPTY12", stage="SUBMISSION",
                                  checklist="contractor")
        self.assertEqual(run["status"], "blocked")
        codes = [r["rule_code"] for r in run["results"]]
        self.assertEqual(codes, ["NO_APPLICABLE_RULES"])
        self.assertEqual(run["results"][0]["outcome"], "unknown")
        self.assertIn("Review blocked. Confirm the applicable requirements "
                      "with the authority.", run["results"][0]["rationale"])

    def test_checklist_without_rules_blocks(self):
        self._activate("TEST-EMPTY12B", [
            rule("QTY_C", "QUANTITY_PRESENT", checklist="contractor")])
        rev = self._batch_rev(quantity=True)
        run = policies.run_checks(self.store, self.preparer, revision_id=rev,
                                  policy_key="TEST-EMPTY12B",
                                  checklist="utility")
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(run["results"][0]["rule_code"], "NO_APPLICABLE_RULES")


if __name__ == "__main__":
    unittest.main()
