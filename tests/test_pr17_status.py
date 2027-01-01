"""PR-17 status audit tests (ADR 22): date-bound windows, exclusive-end
boundary (detail + list), bound-respecting policy resolution, insertion
ordering, precedence/allocation/snapshot provenance pins, as_of semantics."""
import unittest
from datetime import timedelta

from app import authority, cases, projects, signing, status as statussvc
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, MEERA, ROHAN
from app.util import iso_z, now_dt
from tests.support import actor, current_version_id, project_id, seeded_store
from tests import clock

MET = [{"code": "READY", "description": "met (fictional)", "met": True}]


class Pr17Fixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)
        self.admin = actor(self.store, FARAH)
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured",
            event_purpose="COMMISSIONING_DISCHARGE")
        self.rev = self.batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=self.rev,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=self.rev, assertion="none")
        self._positive_assessment()

    def _positive_assessment(self):
        version_id = current_version_id(self.store)
        for dimension, itype in (("site", "EC"),
                                 ("network", "NETWORK_AGREEMENT"),
                                 ("destination", "DESTINATION_ACCEPTANCE")):
            inst = authority.record_instrument(
                self.store, self.officer, profile_version_id=version_id,
                issuer_ref="Issuer (fictional)", instrument_type=itype,
                source_ref=f"O-2 {dimension} instrument (fictional)",
                holder_org_id="ORG-DEV-DEMO", phase="PHASE-1", point_ref="P-2",
                stream_category="INDUSTRIAL_COMMISSIONING",
                validity_mode="continuing",
                jurisdiction="IN-MH (fictional)", parcel_ref="PLOT-DEMO-9 (fictional, Rabale)")
            authority.record_finding(
                self.store, self.officer, profile_version_id=version_id,
                decision="satisfied", instrument_id=inst["id"], phase="PHASE-1",
                point_ref="P-2", stream_category="INDUSTRIAL_COMMISSIONING",
                basis_ref=f"O-2 documented determination {dimension} (fictional)",
                basis_kind="documented_determination", obligation=dimension)
        authority.evaluate(self.store, self.officer,
                           profile_version_id=version_id,
                           stream_category="INDUSTRIAL_COMMISSIONING")

    def _decision(self, **kw):
        kw.setdefault("intent", "EXTERNAL_AUTHORISATION")
        kw.setdefault("issuer_org_id", ISSUER_ORG)
        kw.setdefault("external_ref", "EXT-17 (fictional)")
        kw.setdefault("conditions", MET)
        dec = signing.record_decision(self.store, self.reviewer,
                                      revision_id=self.rev, **kw)
        return signing.verify_decision(self.store, self.officer, dec["id"])

    def status(self, **kw):
        return statussvc.compute_status(self.store, self.preparer,
                                        self.batch["id"], **kw)


class TestWindowBounds(Pr17Fixture):
    def test_date_only_bounds_compute_and_expire_exclusively(self):
        # The bound and the two instants that straddle it are built together (PR-70): a date
        # `to` is exclusive at the next midnight, which is a fact about the pair, not about 2099.
        self._decision(effective_from=clock.day(days=-30),
                       effective_to=clock.day(days=30))
        now = self.status()
        self.assertEqual(now["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        # Date `to` is exclusive at next midnight: still active through the whole of it,
        # expired at the next midnight sharp.
        last_day = self.status(as_of=f"{clock.day(days=30)}T12:00:00Z")
        self.assertEqual(last_day["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        at_end = self.status(as_of=f"{clock.day(days=31)}T00:00:00Z")
        self.assertEqual(at_end["status"], "EXPIRED_OR_EXHAUSTED")
        self.assertIn("AUTHORISATION_WINDOW_EXPIRED", at_end["reason_codes"])

    def test_exclusive_end_instant_boundary_detail_and_list(self):
        end = now_dt() + timedelta(hours=2)
        self._decision(effective_from=iso_z(now_dt() - timedelta(hours=2)),
                       effective_to=iso_z(end))
        before = self.status(as_of=iso_z(end - timedelta(seconds=1)))
        self.assertEqual(before["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        at_end = self.status(as_of=iso_z(end))
        self.assertEqual(at_end["status"], "EXPIRED_OR_EXHAUSTED")
        listed = [s for s in statussvc.list_statuses(
            self.store, self.preparer, project_id=self.pid, as_of=iso_z(end))
            if s["batch_id"] == self.batch["id"]][0]
        self.assertEqual(listed["status"], "EXPIRED_OR_EXHAUSTED")

    def test_as_of_evaluates_window_not_knowledge_time(self):
        # ADR 22: as_of is window/freshness evaluation time.  A decision
        # verified now, evaluated before its window opens, shows FUTURE.
        start = now_dt() + timedelta(hours=2)
        self._decision(effective_from=iso_z(start),
                       effective_to=iso_z(start + timedelta(hours=2)))
        self.assertEqual(self.status()["status"], "FUTURE")
        inside = self.status(as_of=iso_z(start + timedelta(minutes=30)))
        self.assertEqual(inside["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")


class TestPolicyResolution(Pr17Fixture):
    def test_future_effective_policy_not_selected(self):
        st = self.status(event_class="COMMISSIONING_DISCHARGE")
        self.assertIsNotNone(st["policy_version_id"])  # seeded active policy
        self.assertNotIn("NO_ACTIVE_POLICY", st["reason_codes"])
        self.store.conn.execute(
            "UPDATE policy_versions SET effective_from=?",
            (iso_z(now_dt() + timedelta(days=365)),))
        self.store.conn.commit()
        future = self.status(event_class="COMMISSIONING_DISCHARGE")
        self.assertIsNone(future["policy_version_id"])
        self.assertIn("NO_ACTIVE_POLICY", future["reason_codes"])


class TestOrdering(Pr17Fixture):
    def test_list_statuses_insertion_order(self):
        cases.create_batch(self.store, self.preparer, project_id=self.pid,
                           opening_litres_raw="1 kL", opening_state="measured",
                           event_purpose="COMMISSIONING_DISCHARGE")
        cases.create_batch(self.store, self.preparer, project_id=self.pid,
                           opening_litres_raw="2 kL", opening_state="measured",
                           event_purpose="COMMISSIONING_DISCHARGE")
        insertion = [r["id"] for r in self.store.q(
            "SELECT id FROM batches WHERE project_id=? ORDER BY rowid",
            (self.pid,))]
        listed = [s["batch_id"] for s in statussvc.list_statuses(
            self.store, self.preparer, project_id=self.pid)]
        self.assertEqual(listed, insertion)

    def test_snapshot_list_insertion_order(self):
        s1 = statussvc.create_snapshot(self.store, self.preparer,
                                       self.batch["id"])
        s2 = statussvc.create_snapshot(self.store, self.preparer,
                                       self.batch["id"])
        listed = statussvc.list_snapshots(self.store, self.preparer,
                                          self.batch["id"])
        self.assertEqual([s["id"] for s in listed], [s1["id"], s2["id"]])


class TestPrecedencePins(Pr17Fixture):
    def test_last_confirmation_provenance(self):
        verified = self._decision(external_ref="EXT-PROV (fictional)")
        st = self.status()
        self.assertEqual(st["status"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertEqual(st["last_confirmation_at"], verified["verified_at"])
        self.assertEqual(st["last_confirmation_source"], "EXT-PROV (fictional)")

    def test_held_beats_unverified_reasons_preserved(self):
        from app import holds
        from app.util import iso_z as _iso
        holds.record_hold(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, scope_type="BATCH", kind="reported_direction",
            source="call", occurred_at=_iso(now_dt() - timedelta(minutes=5)),
            contact_ref="Duty phone (fictional)")
        st = self.status(source_available=False)
        self.assertEqual(st["status"], "HELD")
        self.assertIn("PROTECTIVE_HOLD_ACTIVE", st["reason_codes"])
        self.assertIn("SOURCE_UNAVAILABLE", st["reason_codes"])

    def test_allocation_exhaustion_at_exact_cap(self):
        from app import actuals
        self._decision(quantity_basis="12000 L")
        self.assertEqual(self.status()["remaining_allocation_litres"], "12000")
        actuals.record_execution_report(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, bucket="NETWORK_MOVEMENT",
            started_at=iso_z(now_dt() - timedelta(minutes=30)),
            quantity_raw="12 kL", quantity_basis="Meter (fictional)",
            operator_ref="Operator (fictional)", receiving_point="P-2",
            source_ref="EXE-17-CAP")
        st = self.status()
        self.assertEqual(st["status"], "EXPIRED_OR_EXHAUSTED")
        self.assertIn("AUTHORISED_QUANTITY_EXHAUSTED", st["reason_codes"])
        self.assertEqual(st["remaining_allocation_litres"], "0")

    def test_snapshot_describes_creation_time_only(self):
        self._decision()
        snap = statussvc.create_snapshot(self.store, self.preparer,
                                         self.batch["id"])
        self.assertFalse(snap["superseded"])
        from app import holds
        holds.record_hold(
            self.store, self.preparer, batch_id=self.batch["id"],
            revision_id=self.rev, scope_type="BATCH", kind="reported_direction",
            source="call", occurred_at=iso_z(now_dt() - timedelta(minutes=5)),
            contact_ref="Duty phone (fictional)")
        again = statussvc.get_snapshot(self.store, self.preparer, snap["id"])
        self.assertEqual(again["snapshot_status_code"],
                         "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertTrue(again["superseded"])
        self.assertTrue(again["snapshot_only_describes_creation_time"])
        self.assertEqual(self.status()["status"], "HELD")


if __name__ == "__main__":
    unittest.main()
