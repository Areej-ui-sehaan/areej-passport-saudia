"""PR-23 HTTP contract: ghost reviewer and spoofed challenger are 422s,
string evidence_kinds is a 422, challenger can withdraw over HTTP, health
marker. Fixture state via domain helpers; asserted surface is HTTP."""
from datetime import timedelta

from app import actuals, authority, cases, projects
from app.seed import ASHA, EPC_ORG, FARAH, KABIR, MEERA
from app.util import now_dt
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture
from tests.test_iteration6_status_holds import iso

DEV_ORG = "ORG-DEV-DEMO"
GHOST = "PER-GHOST-DEMO"


class TestPr23Http(HttpFixture):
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
        report = actuals.record_execution_report(
            self.store, preparer, batch_id=batch["id"], revision_id=rev,
            bucket="RETAINED_OBSERVED",
            started_at=iso(now_dt() - timedelta(minutes=30)),
            quantity_raw="12 kL", quantity_basis="Meter (fictional)",
            operator_ref="Operator (fictional)", receiving_point="P-2",
            source_ref="EXE-HTTP23")
        return preparer, batch, rev, report

    def test_health_release_marker_bumped(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-56")

    def test_ghost_reviewer_and_spoofed_challenger_refused_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, batch, _, report = self._seed()
        url = f"/v1/batches/{batch['id']}/disputes"
        base = {"target_type": "execution_report", "target_id": report["id"],
                "counterstatement": "Disputed (fictional)"}
        status, body = self.call("POST", url, {
            **base, "independent_reviewer_person_id": GHOST}, token=preparer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "PERSON_UNRESOLVED")
        status, body = self.call("POST", url, {
            **base, "challenger_person_id": FARAH}, token=preparer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "CHALLENGER_MISMATCH")
        status, body = self.call("POST", url, {
            **base, "evidence_refs": ["EV-HTTP23"], "evidence_kinds": "receipt"},
            token=preparer_tok)
        self.assertEqual(status, 422, body)

    def test_challenger_withdraws_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, batch, _, report = self._seed()
        status, dispute = self.call("POST", f"/v1/batches/{batch['id']}/disputes", {
            "target_type": "execution_report", "target_id": report["id"],
            "counterstatement": "Disputed (fictional)"}, token=preparer_tok)
        self.assertEqual(status, 201, dispute)
        status, body = self.call("POST", f"/v1/disputes/{dispute['id']}/resolve", {
            "outcome": "withdrawn",
            "resolution_text": "Withdrawn (fictional)"}, token=preparer_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "withdrawn")
