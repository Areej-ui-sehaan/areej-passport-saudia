"""PR-46 over HTTP: the next-project record and the G5 gate that cites it.

The domain decides what the record is; this file checks that the surface exposes
it with the same refusals — a burden that was never measured, a price with no
term behind it, a G5 signature on item names alone, and a record that has been
superseded.
"""
import unittest

from app import decision_record as dr, next_project as np, projects
from app.seed import EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, UTIL_ORG
from tests.support import (actor, complete_next_project, next_policy, project_id)
from tests.test_http_pr24 import Pr24HttpFixture

POLICY_KEY = "IN-MH-TTC-DEMO-2:COMMISSIONING"
DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class Pr46HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        admin = actor(self.store, FARAH)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG, "delegation_ref": DELEGATION})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": DELEGATION})

    def make_next_project(self):
        created = dr.create_from_template(
            self.store, actor(self.store, FARAH),
            template=dr.structure_template(self.store, actor(self.store, FARAH),
                                           self.pid),
            name="Next site (fictional)", programme="IN-MH-TTC-DEMO-2")
        return created["project"]["id"]

    def declare_terms(self, next_project_id=None, **kw):
        body = {"next_project_id": next_project_id or self.make_next_project(),
                "policy_version_id": next_policy(self.store, POLICY_KEY)["id"],
                "price_basis": "PER_CASE", "price_amount_inr": "1200.00",
                "price_basis_ref": "Pilot rate card R-2 (fictional)",
                "receiver_mode": "RECEIVER_LETTER"}
        body.update(kw)
        return self.call("POST", f"/v1/projects/{self.pid}/next-project/terms",
                         body, token=self.admin_tok)

    def measure(self, batch_id=None, **kw):
        body = {"batch_id": batch_id or self.batch_id,
                "organisation_id": EPC_ORG, "role": "contractor",
                "active_minutes": 45, "waiting_minutes": 20,
                "basis_ref": "Time log TL-1 (fictional)"}
        body.update(kw)
        return self.call("POST", f"/v1/projects/{self.pid}/burden", body,
                         token=self.admin_tok)

    def observe(self, token=None):
        return self.call("POST", f"/v1/projects/{self.pid}/next-project", {},
                         token=token or self.admin_tok)

    def sign_g5(self, token, record_id=None, *, role="utility_decision_officer"):
        body = {"items": list(dr.GATES["G5"]["items"]),
                "evidence_ref": "G5 evidence (fictional)", "signer_role": role,
                "project_id": self.pid}
        if record_id is not None:
            body["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "next_project_record"}
                for item in dr.GATES["G5"]["items"]]
        return self.call("POST", "/v1/releases/REL-HTTP/gates/G5/evidence", body,
                         token=token)


class TestTheNextProjectOverHttp(Pr46HttpFixture):
    def test_terms_and_measurements_are_recorded_through_the_surface(self):
        status, terms = self.declare_terms()
        self.assertEqual(status, 201, terms)
        self.assertEqual(terms["price_amount_inr"], "1200.00")
        self.assertEqual(terms["receiver_mode"], "RECEIVER_LETTER")
        status, measurement = self.measure()
        self.assertEqual(status, 201, measurement)
        self.assertEqual(measurement["active_minutes"], 45)
        self.assertEqual(measurement["waiting_minutes"], 20)
        self.assertEqual(measurement["participation_mode"], "attested_only")
        status, listed = self.call("GET", f"/v1/projects/{self.pid}/burden",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["measurements"]), 1)

    def test_an_observation_with_no_terms_is_recorded_and_refused(self):
        status, record = self.observe()
        self.assertEqual(status, 201, record)
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(np.G5_ITEMS))
        self.assertFalse(record["complete"])
        self.assertIn("price_realised", record["failing_items"])
        status, body = self.call("GET", f"/v1/projects/{self.pid}/next-project/g5",
                                 token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G5_EVIDENCE_INCOMPLETE")
        self.assertEqual(body["owners"],
                         ["utility_decision_officer", "records_officer"])

    def test_a_completed_project_answers_with_the_refs_to_cite(self):
        record = complete_next_project(self.store, self.pid)
        status, evidence = self.call("GET",
                                     f"/v1/projects/{self.pid}/next-project/g5",
                                     token=self.records_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual(evidence["record_id"], record["record_id"])
        self.assertEqual([item["item"] for item in evidence["items"]],
                         list(np.G5_ITEMS))
        self.assertEqual({item["ref"] for item in evidence["items"]},
                         {evidence["record_id"]})
        self.assertEqual(evidence["counts"]["attested_only"], 1)
        self.assertTrue(evidence["policy_version_id"])

    def test_the_snapshot_is_readable_on_its_own(self):
        record = complete_next_project(self.store, self.pid)
        status, snapshot = self.call("GET",
                                     f"/v1/projects/{self.pid}/next-project",
                                     token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        self.assertTrue(snapshot["complete"])
        self.assertTrue(snapshot["terms"]["price_basis_ref"])
        self.assertEqual(snapshot["items"]["measured_burden"]["verdict"], "PASS")

    def test_an_actor_without_the_assessment_grant_cannot_observe(self):
        status, body = self.observe(token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_a_measurement_without_a_basis_is_refused_over_http(self):
        status, body = self.measure(basis_ref="")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")

    def test_an_unnamed_next_project_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/next-project/terms",
            {"policy_version_id": next_policy(self.store, POLICY_KEY)["id"],
             "price_basis": "PER_CASE", "price_amount_inr": "1200.00",
             "price_basis_ref": "Rate card (fictional)",
             "receiver_mode": "RECEIVER_LETTER"},
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")


class TestG5OverHttpCitesTheRecord(Pr46HttpFixture):
    def test_g5_without_a_citation_is_refused(self):
        status, body = self.sign_g5(self.officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(body["required_items"], list(dr.GATES["G5"]["items"]))

    def test_a_failing_record_cannot_be_cited(self):
        status, record = self.observe()
        self.assertEqual(status, 201, record)
        status, body = self.sign_g5(self.officer_tok, record["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G5_EVIDENCE_INCOMPLETE")
        self.assertEqual(body["record_id"], record["record_id"])

    def test_a_superseded_record_is_refused(self):
        first = complete_next_project(self.store, self.pid)
        status, second = self.observe()
        self.assertEqual(status, 201, second)
        status, body = self.sign_g5(self.officer_tok, first["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_STALE")
        self.assertEqual(body["current_record_id"], second["record_id"])

    def test_both_accountable_roles_sign_the_record_they_were_shown(self):
        record = complete_next_project(self.store, self.pid)
        for token, role in ((self.officer_tok, "utility_decision_officer"),
                            (self.records_tok, "records_officer")):
            with self.subTest(role=role):
                status, signed = self.sign_g5(token, record["record_id"],
                                              role=role)
                self.assertEqual(status, 201, signed)
                self.assertEqual(signed["signer_role"], role)
                self.assertEqual({entry["ref"]
                                  for entry in signed["evidence_items"]},
                                 {record["record_id"]})
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertNotIn("G5", state["missing_gates"])

    def test_a_role_that_is_not_accountable_is_refused(self):
        record = complete_next_project(self.store, self.pid)
        status, body = self.sign_g5(self.admin_tok, record["record_id"],
                                    role="org_admin")
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(body["accountable_roles"],
                         ["utility_decision_officer", "records_officer"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
