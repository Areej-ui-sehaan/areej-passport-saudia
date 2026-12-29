"""PR-45 over HTTP: the shadow-observation record and the G4 gate that cites it.

The domain decides what the observation is; this file checks that the surface
exposes it with the same refusals — an arrangement the observation watched fail,
a G4 signature on item names alone, a superseded record, and an observation that
cannot even be taken while a dependency blocks new reliance.
"""
import unittest

from app import decision_record as dr, operations, shadow_observation as so
from app.seed import EPC_ORG, FARAH, KABIR, MEERA, UTIL_ORG
from app.util import iso_z, now_dt
from datetime import timedelta
from tests.support import actor, complete_shadow_observation
from tests.test_http_pr24 import Pr24HttpFixture


class Pr45HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]

    def observe(self, token=None, **body):
        return self.call("POST", f"/v1/projects/{self.pid}/shadow-observation",
                         body, token=token or self.admin_tok)

    def age_attestation(self):
        contact = [row for row in operations.list_contacts(self.store)
                   if row["group_key"] == "security_lead"][0]
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET attested_at=? WHERE id=?",
                         (iso_z(now_dt() - timedelta(
                             days=so.CONTACT_ATTESTATION_MAX_AGE_DAYS + 30)),
                          contact["contact_id"]))
        return contact

    def sign_g4(self, token, record_id=None, *, role="org_admin"):
        body = {"items": list(dr.GATES["G4"]["items"]),
                "evidence_ref": "G4 evidence (fictional)", "signer_role": role,
                "project_id": self.pid}
        if record_id is not None:
            body["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "shadow_observation_record"}
                for item in dr.GATES["G4"]["items"]]
        return self.call("POST", "/v1/releases/REL-HTTP/gates/G4/evidence", body,
                         token=token)


class TestTheObservationOverHttp(Pr45HttpFixture):
    def test_an_observation_is_recorded_item_by_item(self):
        status, record = self.observe(batch_id=self.batch_id)
        self.assertEqual(status, 201, record)
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(so.G4_ITEMS))
        self.assertTrue(record["complete"], record["failing_items"])
        self.assertEqual(record["failing_items"], [])
        self.assertIn("not a consent", record["never_grants_permission"])

    def test_a_failing_arrangement_is_recorded_rather_than_hidden(self):
        self.age_attestation()
        status, record = self.observe(batch_id=self.batch_id)
        self.assertEqual(status, 201, record)
        self.assertFalse(record["complete"])
        self.assertEqual(record["failing_items"], ["contact_drill"])
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/shadow-observation/g4",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G4_EVIDENCE_INCOMPLETE")
        self.assertEqual(body["failing_items"], ["contact_drill"])
        self.assertEqual(body["owners"],
                         ["org_admin", "utility_decision_officer"])

    def test_the_snapshot_lists_the_register_and_what_was_not_checked(self):
        record = complete_shadow_observation(self.store, self.pid, self.batch_id)
        status, snapshot = self.call(
            "GET", f"/v1/projects/{self.pid}/shadow-observation",
            token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        self.assertEqual(snapshot["record"]["current"], True)
        self.assertEqual(snapshot["register"], record["register"])
        self.assertTrue(all(entry["owner_person_id"]
                            for entry in snapshot["register"]))
        self.assertEqual(snapshot["nothing_checked"], [])

    def test_a_project_with_nothing_open_says_so_instead_of_passing_silently(self):
        empty = dr.create_from_template(
            self.store, actor(self.store, FARAH),
            template=dr.structure_template(self.store, actor(self.store, FARAH),
                                           self.pid),
            name="Second site (fictional)", programme="IN-MH-TTC-DEMO-2")
        other = empty["project"]["id"]
        status, record = self.call("POST",
                                   f"/v1/projects/{other}/shadow-observation", {},
                                   token=self.admin_tok)
        self.assertEqual(status, 201, record)
        self.assertEqual(record["nothing_checked"],
                         ["unresolved_issues_register"])
        self.assertTrue(record["complete"])
        status, evidence = self.call(
            "GET", f"/v1/projects/{other}/shadow-observation/g4",
            token=self.admin_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual(evidence["nothing_checked"],
                         ["unresolved_issues_register"])

    def test_an_actor_without_the_assessment_grant_cannot_observe(self):
        status, body = self.observe(token=self.preparer_tok,
                                    batch_id=self.batch_id)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_an_outage_blocks_the_observation_rather_than_reading_past_it(self):
        operations.interrupt(self.store, actor(self.store, FARAH), "database",
                             severity=1,
                             summary="Replica lost its head sequence (fictional)")
        status, body = self.observe(batch_id=self.batch_id)
        self.assertEqual(status, 503, body)
        self.assertEqual(body["code"], "DEPENDENCY_UNAVAILABLE")
        self.assertEqual(body["checks"], ["database"])


class TestG4OverHttpCitesTheRecord(Pr45HttpFixture):
    def test_g4_without_a_citation_is_refused(self):
        status, body = self.sign_g4(self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(body["required_items"], list(dr.GATES["G4"]["items"]))

    def test_a_failing_record_cannot_be_cited(self):
        self.age_attestation()
        status, record = self.observe(batch_id=self.batch_id)
        self.assertEqual(status, 201, record)
        status, body = self.sign_g4(self.admin_tok, record["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G4_EVIDENCE_INCOMPLETE")
        self.assertEqual(body["record_id"], record["record_id"])

    def test_a_superseded_record_is_refused(self):
        first = complete_shadow_observation(self.store, self.pid, self.batch_id)
        status, second = self.observe(batch_id=self.batch_id)
        self.assertEqual(status, 201, second)
        status, body = self.sign_g4(self.admin_tok, first["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_STALE")
        self.assertEqual(body["current_record_id"], second["record_id"])

    def test_both_duty_owners_sign_the_record_they_were_shown(self):
        record = complete_shadow_observation(self.store, self.pid, self.batch_id)
        for token, role in ((self.admin_tok, "org_admin"),
                            (self.officer_tok, "utility_decision_officer")):
            with self.subTest(role=role):
                status, signed = self.sign_g4(token, record["record_id"],
                                              role=role)
                self.assertEqual(status, 201, signed)
                self.assertEqual(signed["signer_role"], role)
                self.assertEqual({entry["ref"]
                                  for entry in signed["evidence_items"]},
                                 {record["record_id"]})
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertNotIn("G4", state["missing_gates"])

    def test_a_role_that_is_not_accountable_is_refused(self):
        record = complete_shadow_observation(self.store, self.pid, self.batch_id)
        status, body = self.sign_g4(self.records_tok, record["record_id"],
                                    role="records_officer")
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(body["accountable_roles"],
                         ["org_admin", "utility_decision_officer"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
