"""PR-44 over HTTP: the signed-history record and the G3 gate that cites it.

The domain decides what the record is; this file checks that the surface exposes
it with the same refusals — an archive that examined nothing, a failing archive,
and a G3 signature on item names alone.
"""
import unittest

from app import decision_record as dr, native_evidence, projects, signed_history
from app.seed import EPC_ORG, FARAH, ISSUER_ORG, KABIR, MEERA, UTIL_ORG
from tests.support import actor, complete_signed_history
from tests.test_http_pr24 import Pr24HttpFixture

DELEGATION = "Delegation roster DEMO-ROSTER-1 (fictional)"


class Pr44HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]
        self.officer_tok = self.dev_token(MEERA, UTIL_ORG)

    def examine(self, token=None):
        return self.call("POST", f"/v1/projects/{self.pid}/signed-history",
                         {"batch_id": self.batch_id},
                         token=token or self.records_tok)

    def sign_g3(self, token, record_id=None, *, role="records_officer",
                case_batch_id=None):
        body = {"items": list(dr.GATES["G3"]["items"]),
                "evidence_ref": "G3 evidence (fictional)", "signer_role": role,
                "project_id": self.pid, "case_batch_id": case_batch_id}
        if record_id is not None:
            body["evidence_items"] = [
                {"item": item, "ref": record_id, "kind": "signed_history_record"}
                for item in dr.GATES["G3"]["items"]]
        return self.call("POST", "/v1/releases/REL-HTTP/gates/G3/evidence", body,
                         token=token)


class TestTheArchiveOverHttp(Pr44HttpFixture):
    def test_an_unexamined_archive_is_recorded_and_refused(self):
        status, record = self.examine()
        self.assertEqual(status, 201, record)
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(signed_history.G3_ITEMS))
        self.assertFalse(record["complete"])
        self.assertIn("verified_native_document", record["not_run"])
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/signed-history/g3",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G3_EVIDENCE_NOT_RUN")
        self.assertIn("verified_native_document", body["not_run"])

    def test_a_repaired_archive_answers_with_the_refs_to_cite(self):
        record = complete_signed_history(self.store, self.pid, self.batch_id)
        status, evidence = self.call(
            "GET", f"/v1/projects/{self.pid}/signed-history/g3",
            token=self.records_tok)
        self.assertEqual(status, 200, evidence)
        self.assertEqual([item["item"] for item in evidence["items"]],
                         list(signed_history.G3_ITEMS))
        self.assertEqual({item["ref"] for item in evidence["items"]},
                         {evidence["record_id"]})
        self.assertEqual(evidence["package_id"], record["package_id"])
        self.assertEqual(evidence["withdrawal_id"], record["withdrawal_id"])
        for item in evidence["items"]:
            self.assertGreater(item["checked"], 0)

    def test_the_snapshot_is_readable_on_its_own(self):
        record = complete_signed_history(self.store, self.pid, self.batch_id)
        status, snapshot = self.call(
            "GET", f"/v1/projects/{self.pid}/signed-history",
            token=self.records_tok)
        self.assertEqual(status, 200, snapshot)
        self.assertEqual(snapshot["record"]["record_id"], record["record_id"])
        self.assertTrue(snapshot["complete"])
        package = snapshot["items"]["deliberately_incomplete_package"]
        self.assertEqual(package["detail"]["tampered_outcome"], "INCOMPLETE")

    def test_a_failing_archive_is_incomplete_rather_than_not_run(self):
        native_evidence.register_signed_artefact(
            self.store, actor(self.store, MEERA),
            artefact_kind="NATIVE_SIGNED_DOCUMENT", issuer_org_id=ISSUER_ORG,
            issuer_ref="Signed notice (fictional)",
            raw_content=b"native container (fictional) http",
            media_type="application/pkcs7",
            batch_revision_id=self.store.q1(
                "SELECT id FROM batch_revisions WHERE batch_id=? ORDER BY "
                "revision_no DESC LIMIT 1", (self.batch_id,))["id"])
        record = complete_signed_history(self.store, self.pid, self.batch_id)
        self.assertIn("verified_native_document", record["failing_items"])
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/signed-history/g3",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G3_EVIDENCE_INCOMPLETE")
        self.assertIn("verified_native_document", body["failing_items"])

    def test_an_actor_without_the_export_grant_cannot_record(self):
        status, body = self.call(
            "POST", f"/v1/projects/{self.pid}/signed-history",
            {"batch_id": self.batch_id}, token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")


class TestG3OverHttpCitesTheRecord(Pr44HttpFixture):
    def setUp(self):
        super().setUp()
        admin = actor(self.store, FARAH)
        projects.set_party(self.store, admin, self.pid, "designated_reviewer", {
            "organisation_id": UTIL_ORG, "person_id": KABIR,
            "delegation_ref": DELEGATION})
        for role, org in (("ehs_lead", EPC_ORG), ("consent_holder", UTIL_ORG)):
            projects.set_party(self.store, admin, self.pid, role, {
                "organisation_id": org,
                "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
                "delegation_ref": DELEGATION})

    def test_g3_without_a_citation_is_refused(self):
        status, body = self.sign_g3(self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(body["required_items"], list(dr.GATES["G3"]["items"]))

    def test_a_record_that_examined_nothing_cannot_be_cited(self):
        status, record = self.examine()
        self.assertEqual(status, 201, record)
        status, body = self.sign_g3(self.records_tok, record["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "G3_EVIDENCE_NOT_RUN")
        self.assertEqual(body["owners"], ["records_officer"])

    def test_a_complete_record_is_signed_by_the_records_officer(self):
        complete_signed_history(self.store, self.pid, self.batch_id)
        status, current = self.examine()
        self.assertEqual(status, 201, current)
        self.assertTrue(current["complete"], current["failing_items"])
        status, signed = self.sign_g3(self.records_tok, current["record_id"])
        self.assertEqual(status, 201, signed)
        self.assertEqual(signed["signer_role"], "records_officer")
        self.assertEqual(len(signed["evidence_items"]), 4)
        status, state = self.call("GET", "/v1/releases/REL-HTTP",
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertNotIn("G3", state["missing_gates"])
        self.assertEqual({entry["ref"] for entry in state["gates"]["G3"]
                          ["evidence_items"]}, {current["record_id"]})

    def test_a_role_that_is_not_accountable_is_refused(self):
        complete_signed_history(self.store, self.pid, self.batch_id)
        status, current = self.examine()
        self.assertEqual(status, 201, current)
        status, body = self.sign_g3(self.officer_tok, current["record_id"],
                                    role="utility_decision_officer")
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "GATE_REVIEWER_NOT_ACCOUNTABLE")
        self.assertEqual(body["accountable_roles"], ["records_officer"])

    def test_a_superseded_record_is_refused(self):
        first = complete_signed_history(self.store, self.pid, self.batch_id)
        status, second = self.examine()
        self.assertEqual(status, 201, second)
        status, body = self.sign_g3(self.records_tok, first["record_id"])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "GATE_EVIDENCE_STALE")
        self.assertEqual(body["current_record_id"], second["record_id"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
