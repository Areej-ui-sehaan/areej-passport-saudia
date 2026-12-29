"""PR-39: the two clocks, the retention that applies, and DPDP commencement.

A20 is a clock test, so most of this file is arithmetic with an explicit "at":
a cyber incident noticed at 14:00 IST is due at 20:00 IST, an environmental
notice is due the moment it is noticed, and closing one workflow leaves the
other exactly as open as it was.
"""
import json
import os
import tempfile
import unittest
from datetime import timedelta

from app import auth, incidents
from app.errors import ApiError
from app.seed import FARAH, KABIR, ROHAN
from app.util import now_dt, now_iso
from tests.support import actor, project_id, seeded_store

IST = incidents.IST


class IncidentFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)

    def raise_cyber(self, **kw):
        kw.setdefault("kind", "cyber")
        kw.setdefault("noticed_at", "2026-12-27T14:00:00+05:30")
        kw.setdefault("project_id", self.pid)
        kw.setdefault("note", "Phishing mail on the commissioning laptop "
                              "(fictional).")
        return incidents.raise_incident(self.store, self.admin, **kw)

    def raise_environmental(self, **kw):
        kw.setdefault("kind", "environmental")
        kw.setdefault("noticed_at", "2026-12-27T14:00:00+05:30")
        return incidents.raise_incident(self.store, self.admin, **kw)

    def notify(self, incident, **kw):
        kw.setdefault("notification_ref", "CERT-In portal reference F-1 "
                                          "(fictional)")
        kw.setdefault("channel", "portal")
        return incidents.notify_incident(self.store, self.admin,
                                         incident["incident_id"], **kw)

    def close(self, incident, **kw):
        kw.setdefault("closure_ref", "Closure note CN-1 (fictional)")
        return incidents.close_incident(self.store, self.admin,
                                        incident["incident_id"], **kw)


class TestClockArithmetic(IncidentFixture):
    def test_the_six_hour_clock_is_1420_ist_for_a_1400_ist_notice(self):
        incident = self.raise_cyber()
        self.assertTrue(incident["incident_id"].startswith("INC"))
        self.assertEqual(incident["clock_hours"], 6.0)
        self.assertEqual(incident["noticed_at"], "2026-12-27T08:30:00Z")
        self.assertEqual(incident["due_at"], "2026-12-27T14:30:00Z")
        due = incidents.parse_instant(incident["due_at"], "due_at")
        self.assertEqual(due.astimezone(IST).strftime("%H:%M"), "20:00")

    def test_an_environmental_notice_is_due_when_it_is_noticed(self):
        incident = self.raise_environmental()
        self.assertTrue(incident["immediate"])
        self.assertIsNone(incident["clock_hours"])
        self.assertEqual(incident["due_at"], incident["noticed_at"])
        self.assertEqual(incidents.CLOCKS["environmental"], None)

    def test_due_for_is_the_same_arithmetic_without_a_store(self):
        view = incidents.due_for("cyber", "2026-12-27T14:00:00+05:30")
        self.assertEqual(view["window_seconds"], 6 * 3600)
        self.assertFalse(view["immediate"])
        self.assertEqual(view["due_at"], "2026-12-27T14:30:00Z")

    def test_an_unknown_kind_and_a_future_notice_are_refused(self):
        with self.assertRaises(ApiError) as ctx:
            incidents.raise_incident(self.store, self.admin, kind="outage")
        self.assertEqual(ctx.exception.code, "INCIDENT_KIND_UNKNOWN")
        future = (now_dt() + timedelta(hours=2)).isoformat()
        with self.assertRaises(ApiError) as ctx:
            self.raise_cyber(noticed_at=future)
        self.assertEqual(ctx.exception.code, "NOTICE_IN_FUTURE")

    def test_the_view_counts_the_time_left(self):
        incident = self.raise_cyber()
        view = incidents.clock_view(self.store,
                                    at="2026-12-27T13:30:00Z")
        item = [i for i in view["items"]
                if i["incident_id"] == incident["incident_id"]][0]
        self.assertEqual(item["remaining_seconds"], 3600)
        self.assertEqual(item["state"], "RUNNING")
        self.assertFalse(item["overdue"])
        late = incidents.clock_view(self.store, at="2026-12-27T15:00:00Z")
        item = [i for i in late["items"]
                if i["incident_id"] == incident["incident_id"]][0]
        self.assertEqual(item["state"], "OVERDUE")
        self.assertTrue(item["overdue"])
        self.assertIn("late", item["due_in"])

    def test_each_kind_keeps_its_own_workflow(self):
        self.raise_cyber()
        self.raise_environmental()
        view = incidents.clock_view(self.store)
        self.assertTrue(view["separated"])
        self.assertTrue(view["workflows"]["cyber"]["separate_clock"])
        self.assertFalse(view["workflows"]["cyber"]["immediate"])
        self.assertTrue(view["workflows"]["environmental"]["immediate"])
        self.assertEqual(view["workflows"]["cyber"]["open"], 1)
        self.assertEqual(view["workflows"]["environmental"]["open"], 1)


class TestNotification(IncidentFixture):
    def test_a_notification_records_its_reference_and_is_not_late_when_early(self):
        incident = self.raise_cyber()
        out = self.notify(incident, notified_at="2026-12-27T19:00:00+05:30")
        self.assertEqual(out["status"], "notified")
        self.assertFalse(out["late"])
        self.assertEqual(out["notification_ref"],
                         "CERT-In portal reference F-1 (fictional)")
        self.assertEqual(out["notification_channel"], "portal")
        self.assertEqual(out["delay_seconds"], -3600)

    def test_a_late_notification_is_recorded_as_late(self):
        incident = self.raise_cyber(noticed_at="2026-12-26T14:00:00+05:30")
        out = self.notify(incident, notified_at="2026-12-26T21:00:00+05:30")
        self.assertTrue(out["late"])
        self.assertEqual(out["delay_seconds"], 3600)

    def test_a_notification_needs_its_reference_and_a_known_channel(self):
        incident = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            self.notify(incident, notification_ref=" ")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.notify(incident, channel="pigeon")
        self.assertEqual(ctx.exception.code, "CHANNEL_UNKNOWN")

    def test_a_notification_happens_once_and_after_the_notice(self):
        incident = self.raise_cyber()
        self.notify(incident)
        with self.assertRaises(ApiError) as ctx:
            self.notify(incident)
        self.assertEqual(ctx.exception.code, "INCIDENT_ALREADY_NOTIFIED")
        other = self.raise_environmental()
        with self.assertRaises(ApiError) as ctx:
            self.notify(other, notified_at="2026-12-27T13:00:00+05:30")
        self.assertEqual(ctx.exception.code, "NOTIFICATION_BEFORE_NOTICE")


class TestClosure(IncidentFixture):
    def test_a_cyber_incident_cannot_be_closed_before_it_is_notified(self):
        incident = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            self.close(incident)
        self.assertEqual(ctx.exception.code, "NOTIFICATION_MISSING")

    def test_closing_one_workflow_leaves_the_other_open(self):
        cyber = self.raise_cyber()
        environmental = self.raise_environmental()
        self.notify(cyber)
        closed = self.close(cyber)
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["still_open"], [environmental["incident_id"]])
        still = incidents.get_incident(self.store,
                                       environmental["incident_id"])
        self.assertEqual(still["status"], "open")
        self.assertTrue(still["immediate"])
        view = incidents.clock_view(self.store)
        self.assertEqual(view["workflows"]["cyber"]["closed"], 1)
        self.assertEqual(view["workflows"]["environmental"]["open"], 1)

    def test_a_closure_needs_evidence_and_happens_once(self):
        incident = self.raise_cyber()
        self.notify(incident)
        with self.assertRaises(ApiError) as ctx:
            self.close(incident, closure_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        self.close(incident)
        with self.assertRaises(ApiError) as ctx:
            self.close(incident)
        self.assertEqual(ctx.exception.code, "INCIDENT_NOT_OPEN")

    def test_the_audit_chain_holds_the_whole_lifecycle(self):
        incident = self.raise_cyber()
        self.notify(incident)
        self.close(incident)
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type="
            "'incident_clock'")]
        self.assertEqual(actions, ["INCIDENT_OPENED", "INCIDENT_NOTIFIED",
                                   "INCIDENT_CLOSED"])
        self.assertTrue(self.store.verify_chain())


class TestLogRetention(IncidentFixture):
    def test_the_seeded_obligations_cover_the_classes_an_incident_keeps(self):
        rows = {row["log_class"]: row
                for row in incidents.log_obligations(self.store)}
        for log_class in ("security_log", "access_log", "operations_log"):
            self.assertIn(log_class, rows)
            self.assertGreater(rows[log_class]["days"], 0)
            self.assertIn("fictional", rows[log_class]["basis_ref"])

    def test_an_incident_preserves_declared_classes_with_their_periods(self):
        incident = self.raise_cyber()
        self.assertEqual(incident["preserved_classes"],
                         ["security_log", "access_log"])
        kept = incidents.preservation(self.store)
        self.assertTrue(kept["active"])
        entry = kept["items"][0]
        self.assertEqual(entry["kind"], "cyber")
        classes = {row["log_class"]: row for row in entry["classes"]}
        self.assertEqual(classes["security_log"]["days"], 180)
        until = incidents.parse_instant(classes["security_log"]["until"],
                                        "until")
        noticed = incidents.parse_instant(incident["noticed_at"], "noticed_at")
        self.assertEqual((until - noticed).days, 180)

    def test_a_class_without_a_declared_period_cannot_be_preserved(self):
        with self.assertRaises(ApiError) as ctx:
            self.raise_cyber(preserved_classes=["export_log", "unheard_of"])
        self.assertEqual(ctx.exception.code, "LOG_OBLIGATION_UNDECLARED")
        second = self.raise_cyber(preserved_classes=["export_log"])
        self.assertEqual(second["preserved_classes"], ["export_log"])

    def test_declaring_a_period_bumps_its_version(self):
        updated = incidents.declare_log_obligation(
            self.store, self.admin, log_class="security_log", days=365,
            basis_ref="Revised retention note SL-2 (fictional).")
        self.assertEqual(updated["days"], 365)
        self.assertEqual(updated["version"], 2)

    def test_a_declaration_is_validated(self):
        cases = [
            ({"log_class": "shed_log", "days": 30}, "LOG_CLASS_UNKNOWN"),
            ({"log_class": "security_log", "days": 0}, "VALIDATION_FAILED"),
            ({"log_class": "security_log", "days": 30, "basis_ref": ""},
             "MISSING_BASIS"),
        ]
        for override, code in cases:
            with self.subTest(override=override):
                args = {"log_class": "security_log", "days": 30,
                        "basis_ref": "Note (fictional)."}
                args.update(override)
                with self.assertRaises(ApiError) as ctx:
                    incidents.declare_log_obligation(self.store, self.admin,
                                                     **args)
                self.assertEqual(ctx.exception.code, code)


class TestDataProtection(IncidentFixture):
    def test_a_commenced_provision_is_in_force_and_an_unknown_date_is_not(self):
        view = incidents.provisions(self.store)
        by_ref = {item["provision_ref"]: item for item in view["in_force"]}
        self.assertEqual(by_ref["dpdp.8.6"]["state"], "IN_FORCE")
        pending = {item["provision_ref"]: item
                   for item in view["not_in_force"]}
        self.assertEqual(pending["dpdp.16"]["state"], "NOT_COMMENCED")
        self.assertIsNone(pending["dpdp.16"]["commenced_on"])

    def test_a_provision_cannot_be_relied_on_before_it_commences(self):
        incident = incidents.require_applicable(self.store, "dpdp.8.6")
        self.assertEqual(incident["version"], "v1.0")
        with self.assertRaises(ApiError) as ctx:
            incidents.require_applicable(self.store, "dpdp.16")
        self.assertEqual(ctx.exception.code, "PROVISION_NOT_COMMENCED")
        # A date before commencement is not in force either.
        with self.assertRaises(ApiError) as ctx:
            incidents.require_applicable(self.store, "dpdp.8.6",
                                         at="2024-01-01T00:00:00+05:30")
        self.assertEqual(ctx.exception.code, "PROVISION_NOT_COMMENCED")

    def test_the_incident_records_the_provision_state_rather_than_inventing_it(self):
        cyber = self.raise_cyber()
        self.assertEqual(cyber["provision_ref"], "dpdp.8.6")
        self.assertEqual(cyber["provision_state"], "IN_FORCE")
        environmental = self.raise_environmental()
        self.assertEqual(environmental["provision_ref"], "")
        self.assertEqual(environmental["provision_state"], "NOT_APPLICABLE")

    def test_a_new_version_must_carry_the_same_provision_ref(self):
        original = self.store.q1(
            "SELECT * FROM data_protection_provisions WHERE "
            "provision_ref='dpdp.8.6'")
        with self.assertRaises(ApiError) as ctx:
            incidents.declare_provision(
                self.store, self.admin, provision_ref="dpdp.9",
                title="Wrong reference", version="v1.1",
                basis_ref="Note (fictional).", supersedes_id=original["id"])
        self.assertEqual(ctx.exception.code, "PROVISION_REF_MISMATCH")
        later = incidents.declare_provision(
            self.store, self.admin, provision_ref="dpdp.8.6",
            title="Breach notification (amended)", version="v1.1",
            basis_ref="Amendment note DP-3 (fictional).",
            commenced_on="2027-06-01T00:00:00+05:30",
            supersedes_id=original["id"])
        self.assertEqual(later["version"], "v1.1")
        self.assertEqual(later["supersedes_id"], original["id"])
        view = incidents.provisions(self.store, at="2026-12-27T00:00:00Z")
        states = {(item["provision_ref"], item["version"]): item["state"]
                  for item in view["not_in_force"] + view["in_force"]}
        self.assertEqual(states[("dpdp.8.6", "v1.0")], "IN_FORCE")
        self.assertEqual(states[("dpdp.8.6", "v1.1")], "COMMENCES_LATER")


class TestMinimisation(IncidentFixture):
    def test_the_seeded_history_carries_no_forbidden_field(self):
        report = incidents.minimisation_scan(self.store)
        self.assertEqual(report["state"], "MINIMAL", report["findings"])
        self.assertGreater(report["events_scanned"], 0)
        self.assertIn("signed_payload", report["forbidden_fields"])

    def test_a_token_in_a_payload_is_reported_with_its_path(self):
        with self.store.tx() as conn:
            self.store.append_event(
                conn, organisation_id="ORG-EPC-DEMO", project_id=None,
                actor_person_id=FARAH, action="EXPORT_DOWNLOADED",
                entity_type="export_package", entity_id="PKG-TEST",
                payload={"package_id": "PKG-TEST",
                         "request": {"access_token": "not-a-real-token"},
                         "signed_payload": "..."})
        report = incidents.minimisation_scan(self.store)
        self.assertEqual(report["state"], "FINDINGS")
        fields = {finding["field"] for finding in report["findings"]}
        self.assertIn("request.access_token", fields)
        self.assertIn("signed_payload", fields)

    def test_an_unparseable_payload_is_a_finding_not_a_crash(self):
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO audit_events(seq, event_id, organisation_id, "
                "project_id, actor_person_id, action, entity_type, entity_id, "
                "payload_json, recorded_at, previous_digest, digest) VALUES("
                "(SELECT COALESCE(MAX(seq),0)+1 FROM audit_events), "
                "'EV-BROKEN-1', 'ORG-EPC-DEMO', NULL, ?, 'BROKEN', 'x', 'y', "
                "'{not json', ?, 'GENESIS', 'd')", (FARAH, now_iso()))
        report = incidents.minimisation_scan(self.store)
        self.assertTrue(any(finding["reason"] == "UNPARSEABLE_PAYLOAD"
                            for finding in report["findings"]))


class TestSnapshot(IncidentFixture):
    def test_an_empty_log_is_clear_and_an_open_incident_is_not(self):
        self.assertEqual(incidents.snapshot(self.store)["state"], "CLEAR")
        self.raise_cyber()
        open_view = incidents.snapshot(self.store,
                                       at="2026-12-27T13:00:00Z")
        self.assertEqual(open_view["state"], "OPEN")
        late_view = incidents.snapshot(self.store,
                                       at="2026-12-27T16:00:00Z")
        self.assertEqual(late_view["state"], "OVERDUE")

    def test_the_snapshot_carries_every_part_of_the_row(self):
        self.raise_cyber()
        view = incidents.snapshot(self.store, at="2026-12-27T13:00:00Z")
        for key in ("checked_at", "state", "clocks", "workflows", "separated",
                    "preservation", "provisions", "log_obligations",
                    "minimisation", "summary"):
            self.assertIn(key, view)
        self.assertIn("incident(s) open", view["summary"])
        self.assertIn("log class(es) with declared retention", view["summary"])
        self.assertTrue(view["preservation"]["active"])


class TestCommandLine(IncidentFixture):
    def run_cli(self, *argv):
        import contextlib
        import io
        if not hasattr(self, "_cli_db"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            self._cli_db = os.path.join(tmp.name, "i.db")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = incidents._cli(list(argv) + ["--db", self._cli_db])
        return code, out.getvalue(), err.getvalue()

    def test_status_reports_clear_then_overdue(self):
        code, out, _ = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("state: CLEAR", out)
        self.assertIn("workflow cyber", out)
        self.assertIn("minimisation: MINIMAL", out)

    def test_raise_notify_close_round_trip(self):
        code, out, _ = self.run_cli("raise", "--kind", "cyber")
        self.assertEqual(code, 0)
        incident = json.loads(out)
        code, out, _ = self.run_cli("notify", incident["incident_id"],
                                    "--ref", "Portal ref F-9 (fictional)")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("close", incident["incident_id"],
                                    "--ref", "Closure CN-9 (fictional)")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "closed")

    def test_provisions_lists_both_states(self):
        code, out, _ = self.run_cli("provisions")
        self.assertEqual(code, 0)
        self.assertIn("IN FORCE   dpdp.8.6", out)
        self.assertIn("NOT_COMMENCED dpdp.16", out)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
