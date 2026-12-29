"""PR-19 HTTP contract: a failed primary delivery over HTTP logs the
failure with no phantom backup, acknowledgement is terminal for further
attempts, health marker. Fixture state is built via the domain helpers
on the fixture store; the asserted surface is HTTP."""
from app import authority, cases, escalation, holds, projects
from app.seed import ASHA, EPC_ORG, FARAH, MEERA
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture

DEV_ORG = "ORG-DEV-DEMO"


class TestPr19Http(HttpFixture):
    def _seed(self):
        preparer = actor(self.store, ASHA)
        admin = actor(self.store, FARAH)
        officer = actor(self.store, MEERA)
        pid = project_id(self.store)
        projects.set_party(self.store, admin, pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO (fictional)"})
        projects.set_party(self.store, admin, pid, "consent_holder", {
            "organisation_id": DEV_ORG,
            "legal_name_snapshot": "Konkan (fictional)",
            "delegation_ref": "Delegation roster DEMO (fictional)"})
        batch = cases.create_batch(
            self.store, preparer, project_id=pid,
            opening_litres_raw="12 kL", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE")
        rev = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, preparer, revision_id=rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, preparer, revision_id=rev,
                                        assertion="none")
        version_id = current_version_id(self.store)
        for dimension, itype in (("site", "EC"),
                                 ("network", "NETWORK_AGREEMENT"),
                                 ("destination", "DESTINATION_ACCEPTANCE")):
            inst = authority.record_instrument(
                self.store, officer, profile_version_id=version_id,
                issuer_ref="Issuer (fictional)", instrument_type=itype,
                source_ref=f"O-2 {dimension} instrument (fictional)",
                holder_org_id=DEV_ORG, phase="PHASE-1", point_ref="P-2",
                stream_category="INDUSTRIAL_COMMISSIONING",
                validity_mode="continuing",
                jurisdiction="IN-MH (fictional)", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
            authority.record_finding(
                self.store, officer, profile_version_id=version_id,
                decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
                point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
                basis_ref=f"O-2 determination {dimension} (fictional)",
                basis_kind="documented_determination", obligation=dimension)
        authority.evaluate(self.store, officer, profile_version_id=version_id,
                           stream_category="INDUSTRIAL_COMMISSIONING")
        hold = holds.record_hold(self.store, officer, batch_id=batch["id"],
                                 revision_id=rev, kind="reported_direction",
                                 source="call",
                                 concern_text="Verbal stop (fictional)")
        notice = escalation.list_escalation_notices(self.store, officer, hold["id"])[0]
        return preparer, officer, batch, rev, notice["id"]

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-47")

    def test_failed_delivery_over_http_no_phantom_backup(self):
        officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, _, _, _, nid = self._seed()
        status, body = self.call(
            "POST", f"/v1/escalation-notices/{nid}/attempts",
            {"channel": "phone", "outcome": "failed",
             "failure_reason": "No answer at primary (fictional)"},
            token=officer_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["backup_ref"], "")
        self.assertIsNone(body["backup_person_id"])

    def test_attempt_after_acknowledgement_refused_over_http(self):
        officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, _, _, _, nid = self._seed()
        status, body = self.call(
            "POST", f"/v1/escalation-notices/{nid}/acknowledge",
            {"method": "phone", "response_ref": "CALL-HTTP19 (fictional)"},
            token=officer_tok)
        self.assertEqual(status, 200, body)
        status, body = self.call(
            "POST", f"/v1/escalation-notices/{nid}/attempts",
            {"channel": "phone", "outcome": "failed",
             "failure_reason": "Line down afterwards (fictional)"},
            token=officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOTICE_ALREADY_ACKNOWLEDGED")
