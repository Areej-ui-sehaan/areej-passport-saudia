"""PR-14 HTTP contract: assignee binding, question completeness, resolver
identity, health marker."""
from app.seed import ASHA, EPC_ORG, FARAH, ROHAN, UTIL_ORG
from tests.support import project_id
from tests.test_http_api import HttpFixture

DEST = "Utility review desk (fictional)"


class TestPr14Http(HttpFixture):
    def _rev(self, preparer, admin):
        pid = project_id(self.store)
        for role, spec in (
                ("ehs_lead", {"organisation_id": EPC_ORG,
                              "delegation_ref": "Delegation roster DEMO (fictional)"}),
                ("consent_holder", {"organisation_id": "ORG-DEV-DEMO",
                                    "legal_name_snapshot": "Konkan (fictional)",
                                    "delegation_ref": "Delegation roster DEMO (fictional)"})):
            status, body = self.call("PUT", f"/v1/projects/{pid}/parties/{role}",
                                     spec, token=admin)
            self.assertEqual(status, 200, body)
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": pid, "opening_litres_raw": "12 kL",
            "opening_state": "measured"}, token=preparer)
        self.assertEqual(status, 201, batch)
        rev = batch["revisions"][0]["id"]
        status, _ = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "12 kL", "state": "measured",
            "measurement_source": "Tank gauge (fictional)"}, token=preparer)
        self.assertEqual(status, 200, _)
        status, _ = self.call(
            "POST", f"/v1/revisions/{rev}/declaration-assertion",
            {"assertion": "none"}, token=preparer)
        self.assertEqual(status, 200, _)
        return rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-62")

    def test_ghost_assignee_refused_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        rev = self._rev(preparer, admin)
        status, body = self.call("POST", f"/v1/revisions/{rev}/reviews",
                                 {"assignee_person_id": "PER-GHOST-DEMO"},
                                 token=admin)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ASSIGNEE_UNRESOLVED")

    def test_question_and_resolution_identity_binding_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        admin = self.dev_token(FARAH, EPC_ORG, mfa=True)
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        rev = self._rev(preparer, admin)
        status, review = self.call("POST", f"/v1/revisions/{rev}/reviews",
                                   {"assignee_person_id": ROHAN,
                                    "assignee_org_id": UTIL_ORG},
                                   token=admin)
        self.assertEqual(status, 201, review)
        qbody = {"category": "missing_evidence",
                 "field_ref": "quantity.measurement_source",
                 "clause_ref": "Demo cl. 9 (fictional)",
                 "message": "Source missing (fictional)",
                 "next_owner_person_id": ASHA}
        status, body = self.call(
            "POST", f"/v1/reviews/{review['id']}/questions", qbody,
            token=preparer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOT_REVIEW_ASSIGNEE")
        status, asked = self.call(
            "POST", f"/v1/reviews/{review['id']}/questions", qbody,
            token=reviewer)
        self.assertEqual(status, 201, asked)
        qid = asked["questions"][0]["id"]
        status, body = self.call(
            "POST", f"/v1/review-questions/{qid}/resolve",
            {"resolution_text": "Self (fictional)"}, token=reviewer)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "QUESTION_ASKER_CANNOT_RESOLVE")
        status, done = self.call(
            "POST", f"/v1/review-questions/{qid}/resolve",
            {"resolution_text": "Gauge log on record (fictional)"},
            token=preparer)
        self.assertEqual(status, 200, done)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["questions"][0]["resolved_by_person"], ASHA)
