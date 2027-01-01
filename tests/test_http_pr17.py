"""PR-17 HTTP contract: date-bound windows compute over HTTP, exclusive-end
expiry in detail + list, health marker. Fixture state is built via the
domain helpers on the fixture store; the asserted surface is HTTP."""
from datetime import timedelta

from app import authority, cases, projects, signing
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, MEERA, ROHAN
from app.util import iso_z, now_dt
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture
from tests import clock

MET = [{"code": "READY", "description": "met (fictional)", "met": True}]


class TestPr17Http(HttpFixture):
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
            "organisation_id": "ORG-DEV-DEMO",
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
                holder_org_id="ORG-DEV-DEMO", phase="PHASE-1", point_ref="P-2",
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
        self.assertEqual(body["release"], "pr-72")

    def test_date_bound_window_status_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, reviewer, officer, batch, rev = self._seed()
        dec = signing.record_decision(
            self.store, reviewer, revision_id=rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-HTTP17 (fictional)",
            effective_from=clock.day(days=-clock.YEAR * 5),
            effective_to=clock.never_day(),
            conditions=MET)
        signing.verify_decision(self.store, officer, dec["id"])
        status, body = self.call("GET", f"/v1/batches/{batch['id']}/status",
                                 token=preparer_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")

    def test_exclusive_end_expired_in_list_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, reviewer, officer, batch, rev = self._seed()
        end = now_dt() + timedelta(hours=1)
        dec = signing.record_decision(
            self.store, reviewer, revision_id=rev,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-HTTP17B (fictional)",
            effective_from=iso_z(now_dt() - timedelta(hours=1)),
            effective_to=iso_z(end), conditions=MET)
        signing.verify_decision(self.store, officer, dec["id"])
        status, body = self.call(
            "GET", f"/v1/statuses?as_of={iso_z(end)}", token=preparer_tok)
        self.assertEqual(status, 200, body)
        mine = [s for s in body["items"]
                if s["batch_id"] == batch["id"]][0]
        self.assertEqual(mine["status"], "EXPIRED_OR_EXHAUSTED")
