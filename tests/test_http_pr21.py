"""PR-21 HTTP contract: malformed tolerance percent is a 422 (not a
crash), retained override without source is refused, health marker.
Fixture state via domain helpers; asserted surface is HTTP."""
from app import actuals, authority, cases, projects
from app.seed import ASHA, EPC_ORG, FARAH, MEERA
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture

DEV_ORG = "ORG-DEV-DEMO"


class TestPr21Http(HttpFixture):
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
        return preparer, officer, batch, rev

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-64")

    def test_malformed_percent_tolerance_is_422_not_crash(self):
        officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, officer, batch, rev = self._seed()
        actuals.record_execution_report(
            self.store, officer, batch_id=batch["id"], revision_id=rev,
            bucket="RETAINED_OBSERVED", started_at="2026-12-20T00:00:00Z",
            quantity_raw="12 kL", source_ref="RET-HTTP21")
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/closeout-runs",
            {"revision_id": rev, "tolerance_percent": "5%",
             "tolerance_basis_ref": "Demo basis (fictional)"},
            token=officer_tok)
        self.assertEqual(status, 422, body)

    def test_retained_override_without_source_refused_over_http(self):
        officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, _, batch, rev = self._seed()
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/closeout-runs",
            {"revision_id": rev, "tolerance_litres_raw": "100 L",
             "tolerance_basis_ref": "Demo basis (fictional)",
             "retained_observed_litres_raw": "12 kL"},
            token=officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
