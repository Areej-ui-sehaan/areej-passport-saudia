"""PR-20 HTTP contract: an unverified relied decision earns no cover over
HTTP, future-dated activity is refused, health marker. Fixture state is
built via the domain helpers on the fixture store; the asserted surface
is HTTP."""
from datetime import timedelta

from app import authority, cases, projects, signing
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, MEERA, ROHAN
from app.util import iso_z, now_dt
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture

DEV_ORG = "ORG-DEV-DEMO"
MET = [{"code": "READY", "description": "met (fictional)", "met": True}]


class TestPr20Http(HttpFixture):
    def _seed(self):
        preparer = actor(self.store, ASHA)
        admin = actor(self.store, FARAH)
        reviewer = actor(self.store, ROHAN)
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
        return preparer, reviewer, officer, batch, rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-71")

    def test_unverified_relied_decision_no_cover_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, reviewer, _, batch, rev = self._seed()
        dec = signing.record_decision(
            self.store, reviewer, revision_id=rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="UNVER-HTTP20 (fictional)",
            effective_from=iso_z(now_dt() - timedelta(hours=2)),
            effective_to=iso_z(now_dt() + timedelta(hours=2)),
            conditions=MET, quantity_basis="12000 L")
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/execution-reports",
            {"revision_id": rev, "bucket": "NETWORK_MOVEMENT",
             "started_at": iso_z(now_dt() - timedelta(minutes=30)),
             "quantity_raw": "1 kL", "source_ref": "HTTP20-1",
             "relied_decision_id": dec["id"]},
            token=preparer_tok)
        self.assertEqual(status, 201, body)
        self.assertIn("WITHOUT_AUTHORISATION", body["flags"])
        self.assertEqual(body["incident_review_status"], "required")

    def test_future_activity_refused_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, _, _, batch, rev = self._seed()
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/execution-reports",
            {"revision_id": rev, "bucket": "NETWORK_MOVEMENT",
             "started_at": iso_z(now_dt() + timedelta(days=1)),
             "quantity_raw": "1 kL", "source_ref": "HTTP20-FUT"},
            token=preparer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "EXECUTION_IN_FUTURE")
