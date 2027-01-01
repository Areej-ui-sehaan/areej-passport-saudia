"""PR-41 over HTTP: the decision record, the standing basis, the release gates.

The record is the thing a reviewer shows, so what matters here is that the
surface answers with the same facts the domain computed: three rows for a case
with nothing on file, an external summary withheld while any mandatory row is
unknown, a standing determination that only carries a row when it applies, and a
release that stays on hold until every gate has the signature of the role that
owns it.
"""
import unittest

from app import decision_record as dr, discovery, projects
from app.seed import (ASHA, DEV_ORG, EPC_ORG, FARAH, KABIR, MEERA, NIKHIL,
                      UTIL_ORG)
from tests import clock
from tests.support import (complete_next_project, complete_shadow_observation,
                           complete_signed_history, complete_workflow)
from tests.test_http_pr24 import Pr24HttpFixture

#: A row is CURRENT only while its window contains now (PR-70).
CURRENT_FROM, CURRENT_TO = clock.open_window()

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class Pr41HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]
        self.proposal = dr.current_proposal(self.store, self.batch_id)["id"]
        admin = __import__("tests.support", fromlist=["actor"]).actor(
            self.store, FARAH)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": UTIL_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})
        self.signatory_tok = self.dev_token(NIKHIL, EPC_ORG)
        self.verified_doc = self.store.q1(
            "SELECT id FROM evidence_docs WHERE verified=1 ORDER BY created_at, rowid"
        )["id"]
        # G1 cites a discovery record (PR-42); without one it cannot be signed.
        reviewer = __import__("tests.support", fromlist=["actor"]).actor(
            self.store, FARAH)
        self.discovery = discovery.record_discovery(
            self.store, reviewer, project_id=self.pid, phase="PHASE-1",
            holding_entity_org_id=DEV_ORG, basis_kind="INSTRUMENTS",
            instrument_ids=[self.store.q1(
                "SELECT id FROM instruments WHERE instrument_status!='cancelled' "
                "AND superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1")["id"]],
            receiver_mode="RECEIVER_LETTER", reporting_route="INDUSTRIAL_NETWORK",
            reporting_route_channel_id=self.store.q1(
                "SELECT id FROM field_channels WHERE purpose='records' "
                "ORDER BY id LIMIT 1")["id"])
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        # G2 cites a core workflow record (PR-43) and G3 a signed-history
        # record (PR-44).
        self.workflow = complete_workflow(self.store, self.pid, self.batch_id)
        self.signed_history = complete_signed_history(self.store, self.pid,
                                                      self.batch_id)
        # G4 cites a shadow-observation record (PR-45) and G5 a next-project
        # record (PR-46).
        self.observation = complete_shadow_observation(self.store, self.pid,
                                                       self.batch_id)
        self.next_project = complete_next_project(self.store, self.pid)

    def post_row(self, **kw):
        body = {"obligation": "site", "legal_entity_org_id": DEV_ORG,
                "acting_role": "consent_holder", "decision_type": "CONSENT",
                "source_kind": "evidence_doc", "source_id": self.verified_doc,
                "clause_ref": "Condition 4 (fictional)",
                "reporting_basis": "monthly kL",
                "effective_from": CURRENT_FROM,
                "effective_to": CURRENT_TO,
                "receiver_evidence_mode": "NONE_RECORDED",
                "parcel_ref": "PARCEL-1 (fictional)", "revision_id": self.proposal}
        body.update(kw)
        # A row is recorded by a reviewer with the assessment grant; reads use
        # the records role, which is the split the console has too.
        return self.call("POST",
                         f"/v1/cases/{self.batch_id}/decision-record/rows",
                         body, token=self.officer_tok)

    def sign(self, gate, token, role, **kw):
        body = {"items": list(dr.GATES[gate]["items"]),
                "evidence_ref": f"{gate} evidence (fictional)",
                "signer_role": role, "project_id": self.pid}
        if gate == "G1":
            body["evidence_items"] = [
                {"item": item, "ref": self.discovery["record_id"],
                 "kind": "discovery_record"}
                for item in dr.GATES["G1"]["items"]]
        if gate == "G2":
            body["evidence_items"] = [
                {"item": item, "ref": self.workflow["record_id"],
                 "kind": "workflow_record"}
                for item in dr.GATES["G2"]["items"]]
        if gate == "G3":
            body["evidence_items"] = [
                {"item": item, "ref": self.signed_history["record_id"],
                 "kind": "signed_history_record"}
                for item in dr.GATES["G3"]["items"]]
        if gate == "G4":
            body["evidence_items"] = [
                {"item": item, "ref": self.observation["record_id"],
                 "kind": "shadow_observation_record"}
                for item in dr.GATES["G4"]["items"]]
        if gate == "G5":
            body["evidence_items"] = [
                {"item": item, "ref": self.next_project["record_id"],
                 "kind": "next_project_record"}
                for item in dr.GATES["G5"]["items"]]
        body.update(kw)
        return self.call(
            "POST", f"/v1/releases/REL-HTTP/gates/{gate}/evidence", body,
            token=token)


class TestTheRecordOverHttp(Pr41HttpFixture):
    def test_a_case_with_nothing_on_file_has_one_row_per_decision(self):
        status, body = self.call("GET",
                                 f"/v1/cases/{self.batch_id}/decision-record",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual([row["obligation"] for row in body["rows"]],
                         ["site", "network", "destination"])
        self.assertTrue(all(row["status"] == "UNKNOWN" for row in body["rows"]))
        self.assertEqual(body["proposal_revision_id"], self.proposal)
        self.assertIn("not a consent", body["integrity"]["never_grants_permission"])

    def test_a_recorded_row_answers_with_its_thirteen_fields(self):
        status, row = self.post_row()
        self.assertEqual(status, 201, row)
        for field_name in dr.RECORD_FIELDS:
            self.assertIn(field_name, row)
        self.assertEqual(row["status"], "APPROVED_ON_RECORD")

    def test_the_example_summary_withholds_while_the_receiver_is_missing(self):
        self.post_row()
        self.post_row(obligation="network", acting_role="network_controller",
                      decision_type="NETWORK_AGREEMENT",
                      legal_entity_org_id=UTIL_ORG)
        status, body = self.call("GET",
                                 f"/v1/cases/{self.batch_id}/decision-summary",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["positive"])
        self.assertEqual(body["verdict"], "EXTERNAL_SUMMARY_WITHHELD")
        self.assertEqual(set(body["approved_rows"]), {"site", "network"})
        destination = [task for task in body["next_tasks"]
                       if task["obligation"] == "destination"][0]
        self.assertEqual(destination["owner_role"], "destination_operator")
        self.assertIn("another upload of the site consent",
                      destination["not_satisfied_by"])

    def test_a_row_without_a_reference_is_refused_over_http(self):
        status, body = self.post_row(revision_id=None)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REFERENCE_REQUIRED")
        self.assertEqual(body["current_proposal"], self.proposal)

    def test_an_unknown_obligation_lists_what_is_allowed(self):
        status, body = self.post_row(obligation="transport")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "OBLIGATION_UNKNOWN")
        self.assertEqual(body["allowed"], ["site", "network", "destination"])

    def test_an_unverified_source_is_refused_over_http(self):
        unverified = self.store.q1(
            "SELECT id FROM evidence_docs WHERE verified=0 LIMIT 1")["id"]
        status, body = self.post_row(source_id=unverified)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SOURCE_NOT_VERIFIED")

    def test_a_standing_determination_is_declared_listed_and_used(self):
        status, determination = self.call(
            "POST", "/v1/standing-determinations",
            {"project_id": self.pid, "obligation": "network",
             "issuer_org_id": EPC_ORG,
             "reference": "Standing network basis (fictional)",
             "clause_ref": "Clause 7 (fictional)",
             "decision_type": "NETWORK_AGREEMENT",
             "valid_from": CURRENT_FROM,
             "valid_to": CURRENT_TO,
             "parcel_ref": "PARCEL-1 (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 201, determination)
        status, listing = self.call(
            "GET", f"/v1/projects/{self.pid}/standing-determinations",
            token=self.records_tok)
        self.assertEqual(status, 200, listing)
        self.assertEqual(len(listing["items"]), 1)
        status, row = self.post_row(
            obligation="network", acting_role="network_controller",
            decision_type="NETWORK_AGREEMENT", legal_entity_org_id=EPC_ORG,
            revision_id=None,
            standing_determination_id=determination["determination_id"])
        self.assertEqual(status, 201, row)
        self.assertEqual(row["reference"], "STANDING_DETERMINATION")

    def test_a_standing_basis_that_does_not_apply_is_refused_over_http(self):
        status, determination = self.call(
            "POST", "/v1/standing-determinations",
            {"project_id": self.pid, "obligation": "network",
             "issuer_org_id": EPC_ORG,
             "reference": "Standing network basis (fictional)",
             "clause_ref": "Clause 7 (fictional)",
             "decision_type": "NETWORK_AGREEMENT",
             "valid_from": CURRENT_FROM,
             "parcel_ref": "PARCEL-1 (fictional)"}, token=self.admin_tok)
        self.assertEqual(status, 201, determination)
        status, body = self.post_row(
            obligation="network", acting_role="network_controller",
            decision_type="NETWORK_AGREEMENT", legal_entity_org_id=EPC_ORG,
            revision_id=None, parcel_ref="PARCEL-OTHER (fictional)",
            standing_determination_id=determination["determination_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "STANDING_NOT_APPLICABLE")


class TestTheGatesOverHttp(Pr41HttpFixture):
    def test_the_gate_definitions_name_reviewers_and_records(self):
        status, body = self.call("GET", "/v1/release-gates",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["order"], ["G1", "G2", "G3", "G4", "G5"])
        self.assertEqual(body["gates"]["G1"]["signers"],
                         ["ehs_lead", "consent_holder"])
        self.assertIn("a20_result", body["gates"]["G4"]["items"])
        self.assertEqual(sorted(body["rerun"]["acceptances"])[0], "A14")

    def test_a_release_is_on_hold_until_every_gate_is_signed(self):
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertEqual(state["state"], "HOLD")
        self.assertEqual(sorted(state["missing_gates"]),
                         ["G1", "G2", "G3", "G4", "G5"])

        for gate, token, role in (("G1", self.admin_tok, "ehs_lead"),
                                  ("G1", self.records_tok, "consent_holder"),
                                  ("G2", self.signatory_tok, "contractor_signatory"),
                                  ("G2", self.preparer_tok, "contractor_preparer"),
                                  ("G3", self.records_tok, "records_officer"),
                                  ("G4", self.admin_tok, "org_admin"),
                                  ("G4", self.officer_tok, "utility_decision_officer"),
                                  ("G5", self.officer_tok, "utility_decision_officer"),
                                  ("G5", self.records_tok, "records_officer")):
            with self.subTest(gate=gate, role=role):
                status, signed = self.sign(gate, token, role)
                self.assertEqual(status, 201, signed)
                self.assertEqual(signed["signer_role"], role)

        status, ready = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(ready["state"], "READY_FOR_RELEASE", ready)

    def test_a_role_that_is_not_accountable_is_refused_over_http(self):
        status, body = self.sign("G2", self.records_tok, "records_officer")
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(body["accountable_roles"],
                         ["contractor_signatory", "contractor_preparer"])

    def test_incomplete_gate_evidence_is_refused_over_http(self):
        status, body = self.call(
            "POST", "/v1/releases/REL-HTTP/gates/G3/evidence",
            {"items": ["a19_result"], "evidence_ref": "x",
             "signer_role": "records_officer"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_INCOMPLETE")
        self.assertIn("proof_history_survives_withdrawal", body["missing"])

    def test_a_new_state_stales_the_gates_and_lists_the_reruns(self):
        status, signed = self.sign("G3", self.records_tok, "records_officer")
        self.assertEqual(status, 201, signed)
        status, state = self.call(
            "POST", "/v1/releases/REL-HTTP/triggers",
            {"trigger": "NEW_STATE",
             "reason": "Activating a second state (fictional)"},
            token=self.admin_tok)
        self.assertEqual(status, 201, state)
        self.assertEqual(state["state"], "HOLD")
        self.assertTrue(state["gates"]["G3"]["stale"])
        self.assertEqual([item["acceptance"] for item in state["rerun_required"]],
                         ["A14", "A15", "A16", "A17", "A18", "A19", "A20", "A21"])

    def test_the_rerun_matrix_is_readable_on_its_own(self):
        status, body = self.call("GET", "/v1/release-gates/rerun",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertIn("MATERIALLY_DIFFERENT_RECEIVER", body["triggers"])
        self.assertEqual(body["acceptances"]["A21"]["row"], "PR-40")


class TestStructureReuseOverHttp(Pr41HttpFixture):
    def test_a_template_carries_structure_and_no_permission(self):
        status, template = self.call(
            "GET", f"/v1/projects/{self.pid}/structure-template",
            token=self.admin_tok)
        self.assertEqual(status, 200, template)
        self.assertIn("consent_holder", template["party_roles"])
        self.assertIn("instruments", template["never_reusable"])
        status, made = self.call(
            "POST", "/v1/projects/from-template",
            {"source_project_id": self.pid, "name": "Second site (fictional)",
             "programme": "IN-MH-TTC-DEMO-2"}, token=self.admin_tok)
        self.assertEqual(status, 201, made)
        self.assertFalse(made["permissions_inherited"])
        self.assertEqual(made["inherited_counts"],
                         {"instruments": 0, "standing_determinations": 0,
                          "decision_record_rows": 0})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
