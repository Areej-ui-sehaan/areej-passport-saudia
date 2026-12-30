"""PR-4 HTTP contract: status, holds, escalation, actuals, closeout,
follow-up and disputes over /v1."""
from datetime import timedelta

from app import authority
from app.seed import ASHA, EPC_ORG, ISSUER_ORG, KABIR, MEERA, ROHAN, UTIL_ORG
from app.util import now_dt
from tests.support import actor as svc_actor, current_version_id, project_id
from tests.test_http_api import HttpFixture
from tests.test_iteration6_status_holds import iso


class TestPr4Http(HttpFixture):
    def _batch(self, token):
        status, batch = self.call("POST", "/v1/batches", {
            "project_id": project_id(self.store), "opening_litres_raw": "12 kL",
            "opening_state": "measured", "event_purpose": "COMMISSIONING_DISCHARGE",
            "responsible_person_id": ASHA}, token=token)
        self.assertEqual(status, 201, batch)
        rev = batch["revisions"][0]["id"]
        status, _ = self.call("POST", f"/v1/revisions/{rev}/quantity", {
            "raw": "12 kL", "state": "measured",
            "measurement_source": "Tank gauge (fictional)"}, token=token)
        self.assertEqual(status, 200)
        return batch, rev

    def _positive_assessment(self):
        officer = svc_actor(self.store, MEERA)
        version_id = current_version_id(self.store)
        for dimension, itype in (("site", "EC"), ("network", "NETWORK_AGREEMENT"),
                                 ("destination", "DESTINATION_ACCEPTANCE")):
            inst = authority.record_instrument(
                self.store, officer, profile_version_id=version_id,
                issuer_ref="Issuer (fictional)", instrument_type=itype,
                source_ref=f"O-2 {dimension} (fictional)", holder_org_id="ORG-DEV-DEMO",
                phase="PHASE-1", point_ref="P-2",
                stream_category="INDUSTRIAL_COMMISSIONING", validity_mode="continuing",
                jurisdiction="IN-MH (fictional)", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
            authority.record_finding(
                self.store, officer, profile_version_id=version_id, decision="satisfied",
                instrument_id=inst["id"], phase="PHASE-1", point_ref="P-2",
                stream_category="INDUSTRIAL_COMMISSIONING",
                basis_ref=f"O-2 determination {dimension} (fictional)",
                basis_kind="documented_determination", obligation=dimension)
        result = authority.evaluate(self.store, officer, profile_version_id=version_id,
                                    stream_category="INDUSTRIAL_COMMISSIONING")
        self.assertEqual(result["status"], "REQUIREMENTS_RECORDED")

    def test_status_hold_execution_closeout_followup_dispute_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        reviewer = self.dev_token(ROHAN, UTIL_ORG)
        officer = self.dev_token(MEERA, UTIL_ORG)
        records = self.dev_token(KABIR, UTIL_ORG, mfa=True)
        self._positive_assessment()
        batch, rev = self._batch(preparer)
        bid = batch["id"]

        # Verified external decision over HTTP.
        status, dec = self.call("POST", "/v1/decisions", {
            "revision_id": rev, "intent": "EXTERNAL_AUTHORISATION",
            "issuer_org_id": ISSUER_ORG, "external_ref": "A-6-HTTP (fictional)",
            "point_ref": "P-2", "quantity_basis": "12000 L",
            "effective_from": iso(now_dt() - timedelta(hours=2)),
            "effective_to": iso(now_dt() + timedelta(hours=2)),
            "conditions": [{"code": "READY", "description": "met (fictional)",
                            "met": True}]}, token=reviewer)
        self.assertEqual(status, 201, dec)
        status, dec = self.call("POST", f"/v1/decisions/{dec['id']}/verify", {}, token=officer)
        self.assertEqual(status, 200, dec)

        status, st = self.call("GET", f"/v1/batches/{bid}/status", token=preparer)
        self.assertEqual(status, 200, st)
        self.assertEqual(st["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertEqual(st["basis_label"], "Event-specific decision verified")
        self.assertIn("expires_at", st)
        self.assertIn("scope_epochs", st)

        # Verbal hold over HTTP is protective immediately.
        occurred = iso(now_dt() - timedelta(minutes=5))
        hold_body = {
            "scope_type": "BATCH", "kind": "reported_direction", "source": "call",
            "occurred_at": occurred,
            "contact_ref": "Duty phone (fictional)",
            "backup_ref": "Duty backup (fictional)", "backup_person_id": KABIR,
            "backup_org_id": UTIL_ORG}
        status, hold = self.call("POST", f"/v1/batches/{bid}/holds", hold_body,
                                 token=preparer, headers={"Idempotency-Key": "HOLD-HTTP-1"})
        self.assertEqual(status, 201, hold)
        self.assertEqual(hold["status"], "protective")
        # Idempotent replay returns the same hold, not a second one.
        status, replay = self.call("POST", f"/v1/batches/{bid}/holds", hold_body,
                                   token=preparer, headers={"Idempotency-Key": "HOLD-HTTP-1"})
        self.assertEqual((status, replay["id"]), (201, hold["id"]))

        status, st = self.call("GET", f"/v1/batches/{bid}/status", token=preparer)
        self.assertEqual(st["status"], "HELD")
        self.assertEqual(st["histories"]["reliance"], "held")
        self.assertTrue(st["direct_contact"]["route"])

        # Escalation: failed primary assigns backup; ack via phone; reconcile.
        status, notices = self.call("GET", f"/v1/holds/{hold['id']}/escalations", token=officer)
        self.assertEqual(status, 200, notices)
        notice_id = notices["items"][0]["id"]
        status, after = self.call("POST", f"/v1/escalation-notices/{notice_id}/attempts", {
            "channel": "phone", "outcome": "failed",
            "failure_reason": "No answer (fictional)"}, token=officer)
        self.assertEqual(status, 201, after)
        self.assertEqual(after["backup_person_id"], KABIR)
        status, acked = self.call("POST", f"/v1/escalation-notices/{notice_id}/acknowledge", {
            "method": "phone", "response_ref": "CALL-9 (fictional)",
            "acknowledged_by_person": KABIR, "acknowledged_by_org": UTIL_ORG}, token=records)
        self.assertEqual(status, 200, acked)
        self.assertEqual(acked["acknowledgement_status"], "acknowledged")

        # Factual execution during the hold is admitted and flagged.
        status, exe = self.call("POST", f"/v1/batches/{bid}/execution-reports", {
            "bucket": "NETWORK_MOVEMENT", "started_at": iso(now_dt() - timedelta(minutes=1)),
            "quantity_raw": "4.5 kL", "source_ref": "HTTP-EXE-1",
            "quantity_basis": "Meter (fictional)", "receiving_point": "P-2"}, token=preparer)
        self.assertEqual(status, 201, exe)
        self.assertIn("DURING_HOLD", exe["flags"])

        # Closeout without a retained observation stays blocked (inferred != observed).
        status, run = self.call("POST", f"/v1/batches/{bid}/closeout-runs", {
            "tolerance_litres_raw": "500 L",
            "tolerance_basis_ref": "Demo tolerance basis (fictional)"}, token=officer)
        self.assertEqual(status, 201, run)
        self.assertEqual(run["outcome"], "BLOCKED")
        self.assertIn("RETAINED_NOT_OBSERVED", [b["code"] for b in run["blockers"]])

        # Follow-up: missing report derives Unknown.
        status, definition = self.call("POST", "/v1/followup-definitions", {
            "project_id": project_id(self.store), "code": "HTTP-FU-7D",
            "definition_ref": "Utility-approved demo definition (fictional)",
            "window_days": 7}, token=officer)
        self.assertEqual(status, 201, definition)
        status, assignment = self.call("POST", f"/v1/batches/{bid}/followup-assignments", {
            "definition_id": definition["id"], "assignee_person_id": ROHAN}, token=officer)
        self.assertEqual(status, 201, assignment)
        self.assertEqual(assignment["derived_outcome_label"], "Unknown")

        # Dispute on the blocked closeout; independent reviewer resolves.
        status, dispute = self.call("POST", f"/v1/batches/{bid}/disputes", {
            "target_type": "closeout_run", "target_id": run["id"],
            "counterstatement": "Retained gauge differs (fictional)",
            "evidence_refs": ["EVD-HTTP-1"]}, token=preparer)
        self.assertEqual(status, 201, dispute)
        status, dispute = self.call("POST", f"/v1/disputes/{dispute['id']}/assign-reviewer", {
            "independent_reviewer_person_id": KABIR,
            "independent_reviewer_org_id": UTIL_ORG}, token=officer)
        self.assertEqual(status, 200, dispute)
        status, dispute = self.call("POST", f"/v1/disputes/{dispute['id']}/resolve", {
            "outcome": "upheld", "resolution_text": "Evidence accepted (fictional)"},
            token=records)
        self.assertEqual(status, 200, dispute)
        self.assertEqual(dispute["status"], "resolved")

        status, health = self.call("GET", "/health")
        self.assertEqual(health["release"], "pr-62")

    def test_status_snapshot_over_http(self):
        preparer = self.dev_token(ASHA, EPC_ORG)
        batch, rev = self._batch(preparer)
        status, snap = self.call("POST", f"/v1/batches/{batch['id']}/status-snapshots", {},
                                 token=preparer)
        self.assertEqual(status, 201, snap)
        self.assertTrue(snap["is_snapshot"])
        status, items = self.call("GET", f"/v1/batches/{batch['id']}/status-snapshots",
                                  token=preparer)
        self.assertEqual(status, 200, items)
        self.assertEqual(len(items["items"]), 1)
