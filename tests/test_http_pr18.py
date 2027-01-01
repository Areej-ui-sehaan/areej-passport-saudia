"""PR-18 HTTP contract: date-bounded holds record over HTTP and cover,
confirming a released hold is refused, health marker. Fixture state is
built via the domain helpers on the fixture store; the asserted surface
is HTTP."""
from app import authority, cases, holds, projects
from app.seed import ASHA, EPC_ORG, FARAH, MEERA
from tests.support import actor, current_version_id, project_id
from tests.test_http_api import HttpFixture
from tests import clock

DEV_ORG = "ORG-DEV-DEMO"


class TestPr18Http(HttpFixture):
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
        self.assertEqual(body["release"], "pr-73")

    def test_date_bound_hold_over_http_covers(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        _, _, batch, rev = self._seed()
        status, body = self.call(
            "POST", f"/v1/batches/{batch['id']}/holds",
            {"revision_id": rev, "kind": "reported_direction", "source": "call",
             "occurred_at": "2020-01-01", "effective_from": "2020-01-01",
             "effective_to": clock.never_day(),
             "concern_text": "Verbal stop (fictional)"},
            token=preparer_tok)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["status"], "protective")
        status, body = self.call("GET", f"/v1/batches/{batch['id']}/status",
                                 token=preparer_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "HELD")

    def test_confirm_released_hold_refused_over_http(self):
        preparer_tok = self.dev_token(ASHA, EPC_ORG)
        officer_tok = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        _, officer, batch, rev = self._seed()
        hold = holds.record_hold(self.store, officer, batch_id=batch["id"],
                                 revision_id=rev, kind="reported_direction",
                                 source="call",
                                 concern_text="Verbal stop (fictional)")
        holds.release_hold(self.store, officer, hold["id"],
                           release_kind="mistaken_concern",
                           reason="Wrong batch (fictional)",
                           basis_ref="Utility review UR-18 (fictional)")
        status, body = self.call(
            "POST", f"/v1/holds/{hold['id']}/confirm",
            {"issuer_ref": "Duty officer (fictional)"}, token=officer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "HOLD_ALREADY_RELEASED")
        status, body = self.call("GET", f"/v1/holds/{hold['id']}", token=officer_tok)
        self.assertEqual(body["status"], "cleared_mistaken")
