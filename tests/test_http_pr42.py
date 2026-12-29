"""PR-42 over HTTP: the G1 discovery record and the gate that cites it.

The domain decides what a discovery record is; this file checks that the surface
exposes it with the same refusals — an ambiguous basis, a route through a
grievance mailbox, a gate signed on item names alone, and a gate citing a record
that has already been superseded.
"""
import unittest

from app import decision_record as dr, discovery, projects
from app.seed import DEV_ORG, EPC_ORG, FARAH, KABIR, UTIL_ORG
from tests.test_http_pr24 import Pr24HttpFixture


class Pr42HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.instrument_id = self.store.q1(
            "SELECT id FROM instruments WHERE instrument_status!='cancelled' AND "
            "superseded_by_instrument_id IS NULL ORDER BY id LIMIT 1")["id"]

    def channel(self, purpose="records"):
        return self.store.q1(
            "SELECT id FROM field_channels WHERE purpose=? ORDER BY id LIMIT 1",
            (purpose,))["id"]

    def post_discovery(self, token=None, **kw):
        body = {"phase": "PHASE-1", "holding_entity_org_id": DEV_ORG,
                "basis_kind": "INSTRUMENTS",
                "instrument_ids": [self.instrument_id],
                "receiver_mode": "RECEIVER_LETTER",
                "reporting_route": "INDUSTRIAL_NETWORK",
                "reporting_route_channel_id": self.channel()}
        body.update(kw)
        return self.call("POST", f"/v1/projects/{self.pid}/discovery", body,
                         token=token or self.officer_tok)

    def sign_g1(self, token, role, record_id):
        return self.call(
            "POST", "/v1/releases/REL-HTTP/gates/G1/evidence",
            {"items": list(dr.GATES["G1"]["items"]),
             "evidence_ref": "G1 evidence (fictional)", "signer_role": role,
             "project_id": self.pid,
             "evidence_items": [{"item": item, "ref": record_id,
                                 "kind": "discovery_record"}
                                for item in dr.GATES["G1"]["items"]]},
            token=token)


class TestTheDiscoveryRecordOverHttp(Pr42HttpFixture):
    def test_a_record_is_posted_and_read_back_in_the_same_shape(self):
        status, record = self.post_discovery()
        self.assertEqual(status, 201, record)
        self.assertEqual(record["version"], 1)
        self.assertTrue(record["complete"])
        self.assertEqual(record["items"]["phase"], "PHASE-1")
        status, snapshot = self.call("GET", f"/v1/projects/{self.pid}/discovery",
                                     token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        self.assertTrue(snapshot["complete"])
        self.assertEqual(set(snapshot["g1_items"]), set(discovery.G1_ITEM_FIELDS))

    def test_the_g1_evidence_endpoint_answers_with_the_refs_to_cite(self):
        status, record = self.post_discovery()
        self.assertEqual(status, 201, record)
        status, evidence = self.call(
            "GET", f"/v1/projects/{self.pid}/discovery/g1", token=self.records_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual(evidence["record_id"], record["record_id"])
        self.assertEqual(evidence["signers"], ["ehs_lead", "consent_holder"])
        self.assertEqual([item["ref"] for item in evidence["items"]],
                         [record["record_id"]] * 6)

    def test_g1_evidence_is_refused_before_a_record_exists(self):
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/discovery/g1", token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G1_RECORD_MISSING")

    def test_an_ambiguous_basis_is_refused_over_http(self):
        status, body = self.post_discovery(
            exemption_ref="Exemption EX-77 (fictional)")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "BASIS_AMBIGUOUS")

    def test_a_grievance_channel_cannot_carry_the_route_over_http(self):
        status, body = self.post_discovery(
            reporting_route_channel_id=self.channel("grievance"))
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REPORTING_ROUTE_CHANNEL_UNSUITABLE")
        self.assertEqual(body["allowed"], ["records", "decision", "notification"])

    def test_the_records_role_may_read_the_record_but_not_write_one(self):
        status, record = self.post_discovery()
        self.assertEqual(status, 201, record)
        status, body = self.post_discovery(token=self.records_tok, phase="PHASE-2")
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")
        status, snapshot = self.call("GET", f"/v1/projects/{self.pid}/discovery",
                                     token=self.records_tok)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])

    def test_a_second_record_supersedes_the_first_over_http(self):
        status, first = self.post_discovery()
        self.assertEqual(status, 201, first)
        status, second = self.post_discovery(phase="PHASE-2")
        self.assertEqual(status, 201, second)
        self.assertEqual(second["supersedes"], first["record_id"])
        status, snapshot = self.call("GET", f"/v1/projects/{self.pid}/discovery",
                                     token=self.records_tok)
        self.assertEqual([row["version"] for row in snapshot["history"]], [2, 1])
        self.assertEqual(snapshot["record"]["phase"], "PHASE-2")


class TestG1OverHttpCitesTheRecord(Pr42HttpFixture):
    def setUp(self):
        super().setUp()
        admin = __import__("tests.support", fromlist=["actor"]).actor(
            self.store, FARAH)
        projects.set_party(self.store, admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, admin, self.pid, "consent_holder", {
            "organisation_id": UTIL_ORG,
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.records_tok = self.dev_token(KABIR, UTIL_ORG)

    def test_g1_without_a_citation_is_refused(self):
        status, body = self.call(
            "POST", "/v1/releases/REL-HTTP/gates/G1/evidence",
            {"items": list(dr.GATES["G1"]["items"]),
             "evidence_ref": "G1 evidence (fictional)",
             "signer_role": "ehs_lead", "project_id": self.pid},
            token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(body["required_items"], list(dr.GATES["G1"]["items"]))

    def test_g1_signed_against_the_current_record_is_accepted(self):
        status, record = self.post_discovery()
        self.assertEqual(status, 201, record)
        for token, role in ((self.admin_tok, "ehs_lead"),
                            (self.records_tok, "consent_holder")):
            with self.subTest(role=role):
                status, signed = self.sign_g1(token, role, record["record_id"])
                self.assertEqual(status, 201, signed)
                self.assertEqual(len(signed["evidence_items"]), 6)
                self.assertEqual({entry["ref"]
                                  for entry in signed["evidence_items"]},
                                 {record["record_id"]})
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertNotIn("G1", state["missing_gates"])
        self.assertEqual({entry["ref"] for entry in state["gates"]["G1"]
                          ["evidence_items"]}, {record["record_id"]})

    def test_g1_citing_a_superseded_record_is_refused(self):
        status, first = self.post_discovery()
        self.assertEqual(status, 201, first)
        status, second = self.post_discovery(phase="PHASE-2")
        self.assertEqual(status, 201, second)
        status, body = self.sign_g1(self.admin_tok, "ehs_lead",
                                    first["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_STALE")
        self.assertEqual(body["current_record_id"], second["record_id"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
