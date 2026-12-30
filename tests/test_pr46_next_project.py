"""PR-46, G5: the next project — exact counts, measured burden, price realised
and the next project's new policy approval.

Four claims are under test.

First, the **counts** are exact whole numbers per participation mode, they
reconcile with the cases themselves, and an uploaded artefact is named as
excluded rather than quietly counted (A21).

Second, the **burden** is *measured*: every case carries a measurement including
the ones nobody signed, every measurement rests on a basis and a person, the
waiting is recorded beside the effort and left out of it, and a declared baseline
that is missed fails the item rather than being reported as a success.

Third, the **price** is the one that was in force *before* the case was delivered.
A price agreed after the result is a negotiation against a result; a project with
nothing counted reports `null` rather than `0.00`, and a case nobody signed is
named as not charged.

Fourth, the **next project** is a different project that inherited structure and
no discharge permission — nothing on it predates it, nothing is shared with this
one — and the policy it will run under is active and was approved by somebody
other than its author.

G5 follows G4's rule: an item that examined nothing is reported in
`nothing_checked` and does not block. What blocks is a claim the observation
watched fail.
"""
import json
import unittest

from app import (cases, decision_record as dr, next_project as np, policies,
                 projects, signing, submissions)
from app.errors import ApiError
from app.seed import (ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, ROHAN,
                      UTIL_ORG)
from app.util import iso_z, now_dt
from datetime import timedelta
from tests.support import (actor, next_policy, project_id, seeded_store)

POLICY_KEY = "IN-MH-TTC-DEMO-2:COMMISSIONING"
DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class NextProjectFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.reviewer = actor(self.store, ROHAN)
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})

    # -- the world ------------------------------------------------------
    def counted_case(self, litres="12 kL"):
        """A case that is genuinely jointly signed, so it is charged."""
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw=litres,
                                   opening_state="measured")
        revision_id = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=revision_id,
                           raw=litres, state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=revision_id,
                                        assertion="none")
        submissions.seal_revision(self.store, self.preparer,
                                  revision_id=revision_id,
                                  destination="Utility review desk (fictional)")
        decision = signing.record_decision(
            self.store, self.officer, revision_id=revision_id,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-G5 (fictional)")
        signing.verify_decision(self.store, self.records, decision["id"])
        return batch["id"]

    def make_next_project(self, name="Next site (fictional)",
                          programme="IN-MH-TTC-DEMO-2"):
        created = dr.create_from_template(
            self.store, self.admin,
            template=dr.structure_template(self.store, self.admin, self.pid),
            name=name, programme=programme)
        return created["project"]["id"]

    def terms(self, next_project_id=None, policy_version_id=None, **kw):
        args = {"project_id": self.pid,
                "next_project_id": next_project_id or self.make_next_project(),
                "policy_version_id": policy_version_id
                or next_policy(self.store, POLICY_KEY)["id"],
                "price_basis": "PER_CASE", "price_amount_inr": "1200.00",
                "price_basis_ref": "Pilot rate card R-2 (fictional)",
                "receiver_mode": "RECEIVER_LETTER"}
        args.update(kw)
        return np.declare_terms(self.store, self.admin, **args)

    def measure(self, batch_id=None, organisation_id=EPC_ORG, role="contractor",
                active_minutes=45, waiting_minutes=20, **kw):
        return np.record_burden(
            self.store, self.admin, project_id=self.pid,
            batch_id=batch_id or self.batch_id, organisation_id=organisation_id,
            role=role, active_minutes=active_minutes,
            waiting_minutes=waiting_minutes,
            basis_ref=kw.pop("basis_ref", "Time log TL-1 (fictional)"), **kw)

    def measure_every_case(self, **kw):
        for row in self.store.q("SELECT id FROM batches WHERE project_id=? "
                                "ORDER BY id", (self.pid,)):
            self.measure(batch_id=row["id"], **kw)

    def observe(self, project=None):
        return np.record_next_project(self.store, self.admin,
                                      project_id=project or self.pid)

    def complete(self):
        """A record with nothing failing: terms agreed, every case measured."""
        self.terms_id = self.terms()["terms_id"]
        self.measure_every_case()
        return self.observe()

    def item(self, name, record=None):
        return (record or self.observe())["by_item"][name]

    def checks_of(self, item):
        return {check["name"]: check for check in item["checks"]}

    def sign(self, record_id=None, role="utility_decision_officer", who=None,
             release="REL-G5"):
        if record_id is None:
            record_id = self.observe()["record_id"]
        return dr.record_gate_evidence(
            self.store, who or self.officer, release_ref=release, gate="G5",
            items=list(dr.GATES["G5"]["items"]),
            evidence_items=[{"item": item, "ref": record_id,
                             "kind": "next_project_record"}
                            for item in dr.GATES["G5"]["items"]],
            evidence_ref="G5 evidence (fictional)", signer_role=role,
            project_id=self.pid)


class TestTheFourItems(NextProjectFixture):
    def test_the_items_are_the_gate_items_in_the_gate_order(self):
        self.assertEqual(np.G5_ITEMS, dr.GATES["G5"]["items"])
        self.assertEqual(len(np.G5_ITEMS), 4)

    def test_every_item_is_recorded_with_a_verdict_and_an_executed_check(self):
        record = self.complete()
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(np.G5_ITEMS))
        self.assertTrue(record["complete"])
        self.assertEqual(record["failing_items"], [])
        for entry in record["items"]:
            with self.subTest(item=entry["item"]):
                self.assertEqual(entry["verdict"], "PASS", entry["failed"])
                self.assertGreater(entry["checked"], 0)

    def test_the_verdicts_are_the_three_the_prd_allows(self):
        self.assertEqual(np.VERDICTS, ("PASS", "FAIL", "NOTHING_TO_CHECK"))
        self.assertEqual(np._verdict([np._check("never_ran", True, skipped=True)]),
                         "NOTHING_TO_CHECK")
        self.assertEqual(np._verdict([np._check("ran", True),
                                      np._check("never_ran", True, skipped=True)]),
                         "PASS")
        self.assertEqual(np._verdict([np._check("ran", False)]), "FAIL")


class TestTheCountsByParticipationMode(NextProjectFixture):
    def test_the_counts_are_whole_numbers_that_reconcile_with_the_cases(self):
        counts = self.item("case_counts_by_participation_mode")["detail"]["counts"]
        self.assertEqual(set(counts), {mode for mode, _ in
                                       __import__("app.field", fromlist=["x"])
                                       .PARTICIPATION_MODES})
        self.assertTrue(all(isinstance(value, int) for value in counts.values()))
        self.assertEqual(sum(counts.values()), 1)
        self.assertEqual(counts["attested_only"], 1)
        self.assertEqual(counts["jointly_signed"], 0)

    def test_a_mode_with_no_case_is_reported_as_zero_rather_than_missing(self):
        counts = self.item("case_counts_by_participation_mode")["detail"]["counts"]
        self.assertEqual(counts["observed_only"], 0)
        self.assertEqual(counts["unconfirmed"], 0)

    def test_the_counts_move_when_a_case_is_jointly_signed(self):
        self.counted_case()
        counts = self.item("case_counts_by_participation_mode")["detail"]["counts"]
        self.assertEqual(counts["jointly_signed"], 1)
        self.assertEqual(counts["attested_only"], 1)
        self.assertEqual(sum(counts.values()), 2)

    def test_an_uploaded_artefact_is_named_and_not_counted(self):
        detail = self.item("case_counts_by_participation_mode")["detail"]
        self.assertTrue(detail["excluded_artefacts"])
        for entry in detail["excluded_artefacts"]:
            self.assertFalse(entry["counted"])
            self.assertIn("not a joint act", entry["reason"])
        self.assertIn("none as a joint act", detail["summary"])


class TestTheMeasuredBurden(NextProjectFixture):
    def test_no_measurement_is_a_failure_rather_than_a_zero(self):
        self.terms()
        burden = self.item("measured_burden")
        self.assertEqual(burden["verdict"], "FAIL")
        self.assertIn("a_case_was_measured_for_effort", burden["failed"])
        with self.assertRaises(ApiError) as caught:
            np.g5_evidence(self.store, self.admin, self.pid)
        self.assertEqual(caught.exception.code, "G5_EVIDENCE_INCOMPLETE")
        self.assertIn("measured_burden", caught.exception.extra["failing_items"])

    def test_a_case_without_a_measurement_is_a_gap(self):
        self.terms()
        counted = self.counted_case()
        self.measure(batch_id=self.batch_id)
        burden = self.item("measured_burden")
        self.assertEqual(burden["verdict"], "FAIL")
        gap = self.checks_of(burden)[
            "every_case_carries_a_measurement_including_the_abstentions"]
        self.assertFalse(gap["ok"])
        self.assertIn(counted, gap["detail"])

    def test_the_waiting_is_beside_the_effort_and_left_out_of_it(self):
        self.counted_case()
        self.measure_every_case()
        burden = self.item("measured_burden")
        medians = burden["detail"]["medians"][EPC_ORG]
        self.assertEqual(medians["median_active_minutes"], 45.0)
        self.assertEqual(medians["median_including_waiting"], 65.0)
        self.assertEqual(medians["waiting_minutes_excluded"], 40)
        self.assertIn("min active", self.checks_of(burden)[
            "the_effort_figure_is_active_time_and_the_waiting_is_beside_it"]
            ["detail"])

    def test_a_declared_baseline_that_is_missed_fails_the_item(self):
        self.terms(baselines=[{"organisation_id": EPC_ORG, "role": "contractor",
                               "median_minutes": 40,
                               "basis_ref": "Time log TL-0 (fictional)"}],
                   baseline_ref="Baseline TL-0 (fictional)")
        self.measure_every_case(active_minutes=45, waiting_minutes=0)
        burden = self.item("measured_burden")
        self.assertEqual(burden["verdict"], "FAIL")
        target = self.checks_of(burden)["each_declared_burden_target_is_met"]
        self.assertFalse(target["ok"])
        self.assertIn("median must fall to 32.0 min or less", target["detail"])
        self.assertEqual(burden["detail"]["comparison"][0]["target_met"], False)

    def test_a_declared_baseline_that_is_met_reports_the_change(self):
        self.terms(baselines=[{"organisation_id": EPC_ORG, "role": "contractor",
                               "median_minutes": 80,
                               "basis_ref": "Time log TL-0 (fictional)"}],
                   baseline_ref="Baseline TL-0 (fictional)")
        self.measure_every_case(active_minutes=45, waiting_minutes=20)
        burden = self.item("measured_burden")
        self.assertEqual(burden["verdict"], "PASS", burden["failed"])
        entry = burden["detail"]["comparison"][0]
        self.assertEqual(entry["baseline_minutes"], 80)
        self.assertEqual(entry["measured_minutes"], 45.0)
        self.assertEqual(entry["change_minutes"], -35.0)
        self.assertTrue(entry["target_met"])
        self.assertEqual(entry["target"]["metric"], "median_reduction")

    def test_no_baseline_means_no_comparison_rather_than_zero(self):
        self.terms()
        self.measure_every_case()
        burden = self.item("measured_burden")
        target = self.checks_of(burden)["each_declared_burden_target_is_met"]
        self.assertTrue(target["skipped"])
        self.assertEqual(burden["detail"]["comparison"], [])
        self.assertEqual(burden["verdict"], "PASS")

    def test_a_project_with_no_case_reports_nothing_to_check_and_does_not_block(self):
        other = self.make_next_project(name="Empty site (fictional)")
        record = np.record_next_project(self.store, self.admin, project_id=other)
        burden = record["by_item"]["measured_burden"]
        self.assertEqual(burden["verdict"], "NOTHING_TO_CHECK")
        self.assertEqual(burden["checked"], 0)
        self.assertIn("measured_burden", record["nothing_checked"])

    def test_a_measurement_needs_a_basis_a_person_and_a_real_case(self):
        with self.assertRaises(ApiError) as caught:
            np.record_burden(self.store, self.admin, project_id=self.pid,
                             batch_id=self.batch_id, organisation_id=EPC_ORG,
                             role="contractor", active_minutes=45,
                             basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as caught:
            np.record_burden(self.store, self.admin, project_id=self.pid,
                             batch_id=self.batch_id, organisation_id=EPC_ORG,
                             role="contractor", active_minutes=0,
                             basis_ref="Time log (fictional)")
        self.assertEqual(caught.exception.code, "INVALID_MINUTES")
        with self.assertRaises(ApiError) as caught:
            np.record_burden(self.store, self.admin, project_id=self.pid,
                             batch_id=self.batch_id,
                             organisation_id="ORG-GHOST-DEMO", role="utility",
                             active_minutes=5, basis_ref="Time log (fictional)")
        self.assertEqual(caught.exception.code, "ORGANISATION_UNKNOWN")
        with self.assertRaises(ApiError) as caught:
            np.record_burden(self.store, self.admin, project_id=self.pid,
                             batch_id="BAT-NOT-MINE", organisation_id=EPC_ORG,
                             role="contractor", active_minutes=5,
                             basis_ref="Time log (fictional)")
        self.assertEqual(caught.exception.code, "CASE_NOT_IN_PROJECT")
        with self.assertRaises(ApiError) as caught:
            np.record_burden(self.store, self.admin, project_id=self.pid,
                             batch_id=self.batch_id, organisation_id=EPC_ORG,
                             role="regulator", active_minutes=5,
                             basis_ref="Time log (fictional)")
        self.assertEqual(caught.exception.code, "BURDEN_ROLE_UNKNOWN")


class TestThePriceRealised(NextProjectFixture):
    def test_no_term_means_nothing_can_be_realised(self):
        price = self.item("price_realised")
        self.assertEqual(price["verdict"], "FAIL")
        self.assertIn("a_price_term_is_in_force", price["failed"])
        self.assertIsNone(price["detail"]["realised_inr"])

    def test_a_project_with_nothing_counted_realises_null_rather_than_zero(self):
        self.terms()
        price = self.item("price_realised")
        self.assertEqual(price["verdict"], "PASS", price["failed"])
        self.assertIsNone(price["detail"]["realised_inr"])
        self.assertTrue(self.checks_of(price)["a_counted_case_has_been_delivered"]
                        ["skipped"])
        self.assertEqual(price["detail"]["not_counted"][0]["mode"], "attested_only")

    def test_a_counted_case_realises_the_agreed_price_per_case(self):
        self.terms()
        self.counted_case()
        price = self.item("price_realised")
        self.assertEqual(price["verdict"], "PASS", price["failed"])
        self.assertEqual(price["detail"]["realised_inr"], "1200.00")
        self.assertEqual(price["detail"]["counted_cases"], 1)
        self.assertEqual(price["detail"]["per_case"][0]["units"], "1")

    def test_a_per_kl_term_realises_the_volume_on_the_counted_revision(self):
        self.terms(price_basis="PER_KL", price_amount_inr="120.00")
        self.counted_case(litres="12 kL")
        price = self.item("price_realised")
        self.assertEqual(price["verdict"], "PASS", price["failed"])
        self.assertEqual(price["detail"]["per_case"][0]["units"], "12.000")
        self.assertEqual(price["detail"]["realised_inr"], "1440.00")

    def test_a_price_agreed_after_delivery_fails_that_case(self):
        self.terms()
        self.counted_case()
        ahead = iso_z(now_dt() + timedelta(hours=2))
        with self.store.tx() as conn:
            conn.execute("UPDATE next_project_terms SET created_at=?", (ahead,))
        price = self.item("price_realised")
        self.assertEqual(price["verdict"], "FAIL")
        self.assertIn("the_price_was_agreed_before_the_case_was_delivered",
                      price["failed"])

    def test_a_case_nobody_signed_is_named_and_not_charged(self):
        self.terms()
        self.counted_case()
        price = self.item("price_realised")
        self.assertEqual([row["mode"] for row in price["detail"]["not_counted"]],
                         ["attested_only"])
        charged = self.checks_of(price)["only_a_jointly_signed_case_is_charged"]
        self.assertTrue(charged["ok"])
        self.assertIn("1 of 2 cases charged", charged["detail"])


class TestTheNextProjectPolicyApproval(NextProjectFixture):
    def test_without_terms_there_is_no_next_project_to_approve(self):
        policy = self.item("next_project_policy_approval")
        self.assertEqual(policy["verdict"], "FAIL")
        self.assertIn("the_next_project_is_declared", policy["failed"])

    def test_a_different_project_under_an_approved_policy_passes(self):
        next_id = self.make_next_project()
        self.terms(next_project_id=next_id)
        self.measure_every_case()
        item = self.item("next_project_policy_approval")
        self.assertEqual(item["verdict"], "PASS", item["failed"])
        self.assertEqual(item["detail"]["next_project_id"], next_id)
        self.assertNotEqual(next_id, self.pid)
        self.assertEqual(item["detail"]["rerun"],
                         ["A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"])
        self.assertTrue(self.checks_of(item)[
            "the_next_project_inherits_structure_and_no_discharge_permission"]
            ["ok"])

    def test_the_next_project_cannot_be_the_project_being_closed(self):
        with self.assertRaises(ApiError) as caught:
            self.terms(next_project_id=self.pid)
        self.assertEqual(caught.exception.code, "NEXT_PROJECT_IS_CURRENT")

    def test_an_unknown_next_project_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.terms(next_project_id="PRJ-NOT-A-PROJECT")
        self.assertEqual(caught.exception.code, "NEXT_PROJECT_UNKNOWN")

    def test_a_draft_policy_is_not_in_force(self):
        draft = policies.create_policy_version(
            self.store, self.officer, policy_key="DRAFT:COMMISSIONING",
            jurisdiction="IN-MH (fictional)", instrument_ref="i (fictional)",
            rules=[{"rule_code": "R", "clause_ref": "c (fictional)",
                    "stage": "SUBMISSION", "checklist": "shared",
                    "severity": "mandatory",
                    "evaluator_kind": "QUANTITY_PRESENT",
                    "required_evidence": "A quantity.",
                    "reason_text": "Because.", "resolver": "utility_reviewer",
                    "params": {},
                    "test_cases": [{"name": "n", "expected_outcome": "satisfied"}]}])
        self.terms(policy_version_id=draft["id"])
        self.measure_every_case()
        item = self.item("next_project_policy_approval")
        self.assertEqual(item["verdict"], "FAIL")
        self.assertIn("the_next_projects_policy_is_in_force", item["failed"])
        self.assertIn("draft", self.checks_of(item)[
            "the_next_projects_policy_is_in_force"]["detail"])

    def test_a_policy_approved_by_its_own_author_is_not_independent(self):
        policy = next_policy(self.store, POLICY_KEY)
        self.terms(policy_version_id=policy["id"])
        self.measure_every_case()
        with self.store.tx() as conn:
            conn.execute("UPDATE policy_versions SET approved_by_person="
                         "created_by_person WHERE id=?", (policy["id"],))
        item = self.item("next_project_policy_approval")
        self.assertEqual(item["verdict"], "FAIL")
        self.assertIn("the_policy_was_approved_by_somebody_other_than_its_author",
                      item["failed"])

    def test_a_permission_recorded_before_the_next_project_existed_fails(self):
        next_id = self.make_next_project()
        self.terms(next_project_id=next_id)
        self.measure_every_case()
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO standing_determinations(id,project_id,obligation,"
                "issuer_org_id,reference,clause_ref,decision_type,jurisdiction,"
                "holder_org_id,parcel_ref,point_ref,phase,stream_category,"
                "receiver_evidence_mode,valid_from,valid_to,recorded_by,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("SDN-INHERITED", next_id, "network", UTIL_ORG,
                 "Previous site's network basis (fictional)", "Clause 7",
                 "NETWORK_AGREEMENT", "IN-MH (fictional)", EPC_ORG,
                 "PARCEL-1 (fictional)", "P-1", "PHASE-1", "INDUSTRIAL",
                 "LETTER", "2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z",
                 FARAH, "2020-01-01T00:00:00Z"))
        item = self.item("next_project_policy_approval")
        self.assertEqual(item["verdict"], "FAIL")
        self.assertIn("the_next_project_inherits_structure_and_no_discharge_"
                      "permission", item["failed"])
        self.assertEqual(item["detail"]["inherited"]["standing_determinations"], 1)

    def test_the_receiver_mode_must_be_named(self):
        with self.assertRaises(ApiError) as caught:
            self.terms(receiver_mode="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a14_to_a21_are_declared_again_for_the_next_project(self):
        self.terms()
        self.measure_every_case()
        item = self.item("next_project_policy_approval")
        check = self.checks_of(item)[
            "a14_to_a21_are_declared_again_for_the_next_project"]
        self.assertTrue(check["ok"])
        self.assertEqual(check["acceptances"], list(np.RERUN_ACCEPTANCES))
        self.assertEqual(check["triggers"],
                         ["MATERIALLY_DIFFERENT_RECEIVER", "NEW_STATE",
                          "RELEASE_CHANGE"])


class TestTheRecordAndItsGate(NextProjectFixture):
    def test_the_record_versions_and_supersedes_and_the_terms_do_too(self):
        first = self.complete()
        second_terms = self.terms(price_amount_inr="1500.00")
        second = self.observe()
        self.assertEqual(second_terms["supersedes"], self.terms_id)
        self.assertEqual(second["version"], first["version"] + 1)
        self.assertEqual(second["supersedes"], first["record_id"])
        history = np.next_project_history(self.store, self.records, self.pid)
        self.assertEqual([row["record_id"] for row in history],
                         [second["record_id"], first["record_id"]])
        self.assertEqual(history[1]["superseded_by"], second["record_id"])
        latest = np.current_terms(self.store, self.pid)
        self.assertEqual(latest["price_amount_inr"], "1500.00")
        self.assertTrue(latest["supersedes"])

    def test_a_gate_cannot_cite_the_item_names_alone(self):
        with self.assertRaises(ApiError) as caught:
            dr.record_gate_evidence(
                self.store, self.officer, release_ref="REL-G5", gate="G5",
                items=list(dr.GATES["G5"]["items"]),
                evidence_ref="G5 evidence (fictional)",
                signer_role="utility_decision_officer", project_id=self.pid)
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(caught.exception.extra["required_items"],
                         list(dr.GATES["G5"]["items"]))

    def test_a_failing_record_refuses_the_signature_and_names_the_owners(self):
        record = self.terms() and self.observe()
        self.assertIn("measured_burden", record["failing_items"])
        with self.assertRaises(ApiError) as caught:
            self.sign(record_id=record["record_id"])
        error = caught.exception
        self.assertEqual(error.code, "G5_EVIDENCE_INCOMPLETE")
        self.assertIn("measured_burden", error.extra["failing_items"])
        self.assertEqual(error.extra["owners"],
                         ["utility_decision_officer", "records_officer"])
        self.assertEqual(error.extra["record_id"], record["record_id"])

    def test_only_the_current_record_can_be_cited(self):
        first = self.complete()
        second = self.observe()
        with self.assertRaises(ApiError) as caught:
            self.sign(record_id=first["record_id"])
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_STALE")
        self.assertEqual(caught.exception.extra["current_record_id"],
                         second["record_id"])

    def test_both_accountable_roles_sign_the_record_they_were_shown(self):
        record = self.complete()
        first = self.sign(record_id=record["record_id"])
        second = self.sign(record_id=record["record_id"], who=self.records,
                           role="records_officer")
        self.assertEqual([first["signer_role"], second["signer_role"]],
                         ["utility_decision_officer", "records_officer"])
        for signed in (first, second):
            self.assertEqual({entry["ref"] for entry in signed["evidence_items"]},
                             {record["record_id"]})
        state = dr.release_state(self.store, self.admin, "REL-G5")
        self.assertNotIn("G5", state["missing_gates"])

    def test_a_role_that_is_not_accountable_is_refused(self):
        record = self.complete()
        with self.assertRaises(ApiError) as caught:
            self.sign(record_id=record["record_id"], who=self.preparer,
                      role="contractor_preparer")
        self.assertEqual(caught.exception.code, "GATE_REVIEWER_NOT_ACCOUNTABLE")

    def test_recording_is_a_measurement_not_a_permission(self):
        record = self.complete()
        self.assertIn("not a discharge permission", record["never_grants_permission"])
        terms = np.current_terms(self.store, self.pid)
        self.assertIn("not a discharge permission",
                      terms["never_grants_permission"])
        for who in (self.preparer, self.records):
            with self.subTest(person=who.person_id):
                with self.assertRaises(ApiError) as caught:
                    np.record_next_project(self.store, who, project_id=self.pid)
                self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")
        self.assertTrue(np.current_next_project(self.store, self.records, self.pid))

    def test_the_record_leaves_an_event_in_the_audit_trail(self):
        record = self.complete()
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_id IN (?,?)",
            (record["record_id"], np.current_terms(self.store, self.pid)
             ["terms_id"]))]
        self.assertIn("NEXT_PROJECT_RECORDED", actions)
        self.assertIn("NEXT_PROJECT_TERMS_DECLARED", actions)
        self.assertIn("BURDEN_MEASURED", [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE action='BURDEN_MEASURED'")])

    def test_the_evidence_sheet_carries_the_counts_the_price_and_the_policy(self):
        self.terms()
        self.counted_case()
        self.measure_every_case()
        self.observe()
        evidence = np.g5_evidence(self.store, self.admin, self.pid)
        self.assertEqual(evidence["realised_inr"], "1200.00")
        self.assertEqual(evidence["counts"]["jointly_signed"], 1)
        self.assertEqual(evidence["signers"],
                         ["utility_decision_officer", "records_officer"])
        self.assertTrue(evidence["policy_version_id"])
        self.assertTrue(all(entry["ref"] == evidence["record_id"]
                            for entry in evidence["items"]))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
