"""PR-32 operations (PRD 11 / §24): the checks, the roster, the alarm.

The acceptance row is behavioural — interrupt a dependency and see the alert,
the named check and the closed reliance gate — and the HTTP suite carries that.
This file asserts the machinery underneath: that a check which cannot answer
reports unavailable rather than healthy, that a staffed window is a real
window in the contact's own time zone, that a fallback counts only after a
drill, and that reliance reopens only when a person has acknowledged the alarm.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import timedelta

from app import auth, operations
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA, NIKHIL, UTIL_ORG
from app.util import canonical_json, now_dt, now_iso, sha256_hex
from tests.support import actor, project_id, seeded_store


def free_window():
    """A window that does not cover 'now' (so a group reads as uncovered)."""
    local = operations._dt().astimezone(operations._zone("Asia/Kolkata"))
    start = (local + timedelta(hours=3)).strftime("%H:%M")
    end = (local + timedelta(hours=5)).strftime("%H:%M")
    return start, end


class OperationsFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.records = actor(self.store, KABIR)
        self.officer = actor(self.store, MEERA)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]

    def snapshot(self, **kw):
        return operations.snapshot(self.store, self.admin, **kw)

    def check_state(self, key):
        for item in self.snapshot()["checks"]:
            if item["key"] == key:
                return item
        raise AssertionError(key)

    def interrupt(self, key="current_status", **kw):
        kw.setdefault("severity", 1)
        kw.setdefault("summary", "The current-status check is not answering "
                                 "(fictional drill).")
        return operations.interrupt(self.store, self.admin, key, **kw)

    def acknowledge_all(self, incident):
        out = []
        for alert in incident["alerts"]:
            if alert["acknowledged"]:
                continue
            out.append(operations.acknowledge_alert(
                self.store, self.admin, alert["alert_id"],
                acknowledgement_ref="Duty engineer call-back (fictional)"))
        return out

    def close(self, incident, **kw):
        kw.setdefault("closure_note", "Dependency restored and verified "
                                      "(fictional drill).")
        kw.setdefault("evidence_ref", "Restore note DEMO-RESTORE-1 (fictional).")
        return operations.close_incident(self.store, self.admin,
                                         incident["incident_id"], **kw)


class TestRegistry(unittest.TestCase):
    def test_every_check_names_its_owner_escalation_and_fallback(self):
        keys = [spec["key"] for spec in operations.CHECKS]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), 10)
        for spec in operations.CHECKS:
            with self.subTest(check=spec["key"]):
                self.assertIn(spec["owner_group"], operations.GROUPS)
                self.assertIn(spec["escalation_group"], operations.GROUPS)
                self.assertIsInstance(spec["affects_reliance"], bool)
                self.assertTrue(spec["fallback_ref"])
                self.assertTrue(spec["description"])
                self.assertIn(spec["key"], operations.PROBES)

    def test_the_five_prd_signals_are_all_represented(self):
        keys = {spec["key"] for spec in operations.CHECKS}
        for key in ("database", "current_status", "receipt_journal",
                    "sequence_witness", "notification_delivery", "task_queue",
                    "grant_expiry", "escalation_roster"):
            self.assertIn(key, keys)

    def test_only_reliance_bearing_checks_close_the_gate(self):
        reliance = {spec["key"] for spec in operations.CHECKS
                    if spec["affects_reliance"]}
        self.assertEqual(reliance, {"database", "current_status",
                                    "receipt_journal", "sequence_witness"})

    def test_unknown_dependency_is_refused_with_the_list(self):
        with self.assertRaises(ApiError) as ctx:
            operations.check("no-such-check")
        self.assertEqual(ctx.exception.code, "DEPENDENCY_UNKNOWN")
        self.assertIn("current_status", ctx.exception.body("x")["allowed"])


class TestStaffedWindows(unittest.TestCase):
    def contact(self, **kw):
        base = {"time_zone": "Asia/Kolkata", "staffed_from": "09:00",
                "staffed_to": "17:00", "days_json": "[]"}
        base.update(kw)
        return base

    def at(self, iso):
        return operations._dt(iso)

    def test_a_daytime_window_covers_only_its_hours(self):
        contact = self.contact()
        self.assertTrue(operations.staffed_at(
            contact, self.at("2026-12-28T10:30:00+05:30")))
        self.assertFalse(operations.staffed_at(
            contact, self.at("2026-12-28T08:59:00+05:30")))
        self.assertFalse(operations.staffed_at(
            contact, self.at("2026-12-28T17:00:00+05:30")))

    def test_the_window_is_read_in_the_contacts_time_zone(self):
        contact = self.contact()
        # 05:00 UTC is 10:30 in Kolkata: inside the window.
        self.assertTrue(operations.staffed_at(
            contact, self.at("2026-12-28T05:00:00Z")))
        london = self.contact(time_zone="Europe/London")
        # The same instant is 05:00 in London: outside the window.
        self.assertFalse(operations.staffed_at(
            london, self.at("2026-12-28T05:00:00Z")))

    def test_an_overnight_window_wraps_midnight(self):
        contact = self.contact(staffed_from="22:00", staffed_to="06:00")
        self.assertTrue(operations.staffed_at(
            contact, self.at("2026-12-28T23:15:00+05:30")))
        self.assertTrue(operations.staffed_at(
            contact, self.at("2026-12-28T02:00:00+05:30")))
        self.assertFalse(operations.staffed_at(
            contact, self.at("2026-12-28T12:00:00+05:30")))

    def test_weekdays_are_honoured(self):
        # 2026-12-27 is a Sunday (weekday 6); 2026-12-28 is a Monday.
        weekdays = self.contact(days_json="[0,1,2,3,4]")
        self.assertFalse(operations.staffed_at(
            weekdays, self.at("2026-12-27T10:00:00+05:30")))
        self.assertTrue(operations.staffed_at(
            weekdays, self.at("2026-12-28T10:00:00+05:30")))

    def test_an_equal_window_means_staffed_all_day(self):
        contact = self.contact(staffed_from="00:00", staffed_to="00:00")
        for hour in ("00:00", "06:30", "23:59"):
            self.assertTrue(operations.staffed_at(
                contact, self.at(f"2026-12-28T{hour}:00+05:30")))

    def test_the_seeded_roster_covers_every_group_now(self):
        store = seeded_store()
        view = operations.roster(store)
        self.assertEqual(view["uncovered"], [])
        self.assertEqual(view["unattested"], [])
        self.assertGreaterEqual(view["staffed_now"],
                                len(operations.REQUIRED_GROUPS))


class TestContacts(OperationsFixture):
    def register(self, **kw):
        base = {"group_key": "duty_engineer", "display_name": "Night duty line",
                "channel": "phone", "contact_ref": "+91-22-0000-0199 (fictional)",
                "organisation_id": UTIL_ORG}
        base.update(kw)
        return operations.register_contact(self.store, self.admin, **base)

    def attest(self, contact_id, **kw):
        base = {"performed_by": "Operations owner (fictional)",
                "performed_at": now_iso(),
                "expected": "The night line answers.",
                "observed": "Answered and named the duty engineer.",
                "evidence_ref": "Call log DEMO-CALL-9 (fictional)",
                "approver": "Operations owner (fictional)"}
        base.update(kw)
        return operations.attest_contact(self.store, self.admin, contact_id, **base)

    def test_a_registered_contact_is_listed_but_not_assumed_working(self):
        contact = self.register()
        self.assertTrue(contact["staffed_now"])
        self.assertFalse(contact["attested"])
        listed = operations.list_contacts(self.store, self.admin)
        self.assertIn(contact["contact_id"], [row["contact_id"] for row in listed])

    def test_the_attestation_is_a_test_record_not_a_flag(self):
        contact = self.register()
        result = self.attest(contact["contact_id"])
        self.assertTrue(result["attested"])
        record = result["test_record"]
        for field in ("release", "fixture", "performer", "performed_at",
                      "expected", "observed", "evidence_ref", "approver",
                      "outcome"):
            self.assertIn(field, record)
        refreshed = [row for row in operations.list_contacts(self.store, self.admin)
                     if row["contact_id"] == contact["contact_id"]][0]
        self.assertTrue(refreshed["attested"])
        self.assertEqual(refreshed["attestation_ref"],
                         "Call log DEMO-CALL-9 (fictional)")

    def test_a_failed_attestation_stays_visible_and_does_not_attest(self):
        contact = self.register()
        result = self.attest(contact["contact_id"], outcome="FAILED",
                             observed="No answer after six rings.")
        self.assertFalse(result["attested"])
        self.assertEqual(result["test_record"]["outcome"], "FAILED")
        refreshed = [row for row in operations.list_contacts(self.store, self.admin)
                     if row["contact_id"] == contact["contact_id"]][0]
        self.assertFalse(refreshed["attested"])
        self.assertEqual(refreshed["test_record"]["observed"],
                         "No answer after six rings.")

    def test_attestation_needs_every_field_of_the_record(self):
        contact = self.register()
        with self.assertRaises(ApiError) as ctx:
            operations.attest_contact(self.store, self.admin,
                                      contact["contact_id"],
                                      performed_by="Ops (fictional)",
                                      performed_at=now_iso(),
                                      expected="", observed="x",
                                      evidence_ref="y", approver="z")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_attestation_cannot_be_dated_in_the_future(self):
        contact = self.register()
        future = (now_dt() + timedelta(hours=2)).isoformat()
        with self.assertRaises(ApiError) as ctx:
            self.attest(contact["contact_id"], performed_at=future)
        self.assertEqual(ctx.exception.code, "TEST_IN_FUTURE")

    def test_a_contact_outside_its_window_leaves_the_group_uncovered(self):
        start, end = free_window()
        self.register(staffed_from=start, staffed_to=end,
                      display_name="Later shift only")
        # Retire the seeded 24x7 duty engineer so nothing covers "now".
        for row in operations.list_contacts(self.store, self.admin,
                                            group_key="duty_engineer"):
            if row["contact_id"] and row["staffed_now"]:
                operations.retire_contact(self.store, self.admin,
                                          row["contact_id"],
                                          reason="Roster change (fictional)")
        view = operations.roster(self.store)
        self.assertIn("duty_engineer", view["uncovered"])
        self.assertEqual(self.check_state("escalation_roster")["state"], "DEGRADED")

    def test_unknown_group_channel_window_day_and_zone_are_refused(self):
        cases = [
            ({"group_key": "night_shift"}, "GROUP_UNKNOWN"),
            ({"channel": "pigeon"}, "CHANNEL_UNKNOWN"),
            ({"staffed_from": "25:00"}, "VALIDATION_FAILED"),
            ({"days": [9]}, "INVALID_DAYS"),
            ({"time_zone": "Mars/Olympus"}, "INVALID_TIME_ZONE"),
            ({"contact_ref": ""}, "MISSING_BASIS"),
        ]
        for override, code in cases:
            with self.subTest(override=override):
                with self.assertRaises(ApiError) as ctx:
                    self.register(**override)
                self.assertEqual(ctx.exception.code, code)

    def test_retiring_a_contact_requires_a_reason(self):
        contact = self.register()
        with self.assertRaises(ApiError) as ctx:
            operations.retire_contact(self.store, self.admin,
                                      contact["contact_id"], reason="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        retired = operations.retire_contact(
            self.store, self.admin, contact["contact_id"],
            reason="Shift ended (fictional)")
        self.assertEqual(retired["status"], "retired")
        listed = [row for row in operations.list_contacts(self.store, self.admin)
                  if row["contact_id"] == contact["contact_id"]][0]
        self.assertFalse(listed["attested"])


class TestFallbacks(OperationsFixture):
    def test_the_seeded_fallbacks_are_tested_and_current(self):
        rows = operations.list_fallbacks(self.store, self.admin)
        self.assertEqual(len(rows), len(operations.CHECKS))
        self.assertTrue(all(row["state"] == "CURRENT" for row in rows))

    def test_declaring_an_instruction_resets_the_drill(self):
        operations.set_fallback(self.store, self.admin, "task_queue",
                                instruction="Replay from the outbox.",
                                instruction_ref="Runbook QR-9 (fictional)")
        state = operations.fallback_state(self.store, "task_queue")
        self.assertEqual(state["state"], "UNTESTED")
        self.assertIsNone(state["tested_at"])
        self.assertEqual(state["instruction_ref"], "Runbook QR-9 (fictional)")

    def test_a_drill_makes_it_current_and_a_failed_drill_does_not(self):
        operations.set_fallback(self.store, self.admin, "signer_provider",
                                instruction="Use the offline ceremony.",
                                instruction_ref="Card SG-9 (fictional)")
        passed = operations.test_fallback(
            self.store, self.admin, "signer_provider",
            performed_by="Operations owner (fictional)", performed_at=now_iso(),
            expected="The offline ceremony signs the packet.",
            observed="Packet signed offline and verified.", 
            evidence_ref="Drill note DEMO-DRILL-9 (fictional)",
            approver="Operations owner (fictional)")
        self.assertTrue(passed["tested"])
        self.assertEqual(passed["fallback"]["state"], "CURRENT")
        self.assertTrue(passed["fallback"]["expires_at"])
        failed = operations.test_fallback(
            self.store, self.admin, "signer_provider",
            performed_by="Operations owner (fictional)", performed_at=now_iso(),
            expected="The offline ceremony signs the packet.",
            observed="The kit refused the key.", 
            evidence_ref="Drill note DEMO-DRILL-10 (fictional)",
            approver="Operations owner (fictional)", outcome="FAILED")
        self.assertFalse(failed["tested"])
        self.assertEqual(failed["fallback"]["state"], "UNTESTED")
        self.assertIsNone(failed["fallback"]["expires_at"])
        self.assertEqual(failed["test_record"]["outcome"], "FAILED")

    def test_a_fallback_that_is_not_declared_cannot_be_tested(self):
        with self.store.tx() as conn:
            conn.execute("DELETE FROM operations_fallbacks WHERE "
                         "dependency_key='export_assembler'")
        with self.assertRaises(ApiError) as ctx:
            operations.test_fallback(
                self.store, self.admin, "export_assembler",
                performed_by="Ops", performed_at=now_iso(), expected="x",
                observed="y", evidence_ref="z", approver="w")
        self.assertEqual(ctx.exception.code, "FALLBACK_NOT_DECLARED")

    def test_a_stale_drill_is_reported_as_stale(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_fallbacks SET expires_at=? "
                         "WHERE dependency_key='task_queue'",
                         ((now_dt() - timedelta(days=1)).isoformat(),))
        self.assertEqual(operations.fallback_state(self.store,
                                                    "task_queue")["state"],
                         "STALE")
        self.assertEqual(self.check_state("task_queue")["fallback_state"], "STALE")


class TestInterruptAndReliance(OperationsFixture):
    def test_an_interruption_alerts_the_owning_and_escalating_groups(self):
        result = self.interrupt("current_status")
        incident = result["incident"]
        self.assertEqual(incident["status"], "open")
        self.assertEqual(incident["alert_state"], "ALERTED")
        groups = {alert["group_key"] for alert in incident["alerts"]}
        self.assertEqual(groups, {"duty_engineer", "utility_owner"})
        required = [alert for alert in incident["alerts"] if alert["required"]]
        self.assertEqual(len(required), 2)  # one required recipient per group
        for alert in incident["alerts"]:
            self.assertEqual(alert["status"], "dispatched")
            self.assertTrue(alert["contact_ref"])
            self.assertFalse(alert["acknowledged"])

    def test_the_check_is_named_and_reliance_is_blocked(self):
        self.interrupt("current_status")
        snapshot = self.snapshot()
        unavailable = [item["key"] for item in snapshot["unavailable_checks"]]
        self.assertEqual(unavailable, ["current_status"])
        self.assertTrue(snapshot["reliance"]["blocked"])
        labels = [item["label"] for item in snapshot["reliance"]["blocked_by"]]
        self.assertEqual(labels, ["Authoritative current-status check"])
        self.assertIn("Authoritative current-status check",
                      snapshot["reliance"]["message"])
        self.assertEqual(self.check_state("current_status")["source"], "interrupted")

    def test_a_new_reliance_action_is_refused_with_the_check_named(self):
        self.interrupt("current_status")
        from app import cases
        with self.assertRaises(ApiError) as ctx:
            cases.create_batch(self.store, self.admin, project_id=self.pid,
                               opening_litres_raw="1 kL",
                               opening_state="measured")
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(ctx.exception.code, "DEPENDENCY_UNAVAILABLE")
        body = ctx.exception.body("x")
        self.assertEqual(body["checks"], ["current_status"])
        self.assertEqual(body["blocked_by"][0]["label"],
                         "Authoritative current-status check")
        self.assertIn("CONTACT_THE_STAFFED_GROUP", body["next_actions"])
        self.assertTrue(body["incident_ids"])

    def test_reads_and_operations_actions_stay_reachable_while_blocked(self):
        self.interrupt("current_status")
        from app import cases
        # A read of an existing case, the operations view and the incident
        # itself all still work: a blocked copy must be inspectable.
        self.assertTrue(cases.get_batch(self.store, self.admin, self.batch_id)["id"])
        self.assertTrue(self.snapshot()["reliance"]["blocked"])
        self.assertEqual(operations.list_incidents(self.store, self.admin,
                                                   status="open")[0]["status"],
                         "open")

    def test_a_second_interruption_of_the_same_check_is_refused(self):
        self.interrupt("current_status")
        with self.assertRaises(ApiError) as ctx:
            self.interrupt("current_status")
        self.assertEqual(ctx.exception.code, "INCIDENT_ALREADY_OPEN")

    def test_severity_and_summary_are_validated(self):
        with self.assertRaises(ApiError) as ctx:
            operations.interrupt(self.store, self.admin, "current_status",
                                 severity=7, summary="x")
        self.assertEqual(ctx.exception.code, "INVALID_SEVERITY")
        with self.assertRaises(ApiError) as ctx:
            operations.interrupt(self.store, self.admin, "current_status",
                                 severity=1, summary=" ")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")

    def test_an_unalerted_interruption_still_blocks_reliance(self):
        start, end = free_window()
        for row in operations.list_contacts(self.store, self.admin):
            if row["group_key"] in {"duty_engineer", "utility_owner"}:
                operations.retire_contact(self.store, self.admin,
                                          row["contact_id"],
                                          reason="Off shift (fictional)")
        operations.register_contact(
            self.store, self.admin, group_key="duty_engineer",
            display_name="Later shift", channel="phone",
            contact_ref="+91-22-0000-0198 (fictional)",
            staffed_from=start, staffed_to=end)
        result = self.interrupt("current_status")
        self.assertEqual(result["incident"]["alert_state"], "UNALERTED")
        self.assertEqual(result["incident"]["alerts"], [])
        self.assertTrue(result["reliance"]["blocked"])

    def test_an_interruption_without_a_declared_fallback_needs_a_note(self):
        with self.store.tx() as conn:
            conn.execute("DELETE FROM operations_fallbacks WHERE "
                         "dependency_key='current_status'")
        with self.assertRaises(ApiError) as ctx:
            self.interrupt("current_status")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        result = self.interrupt("current_status",
                                fallback_note="Holding all status answers at "
                                              "the duty desk (fictional).")
        self.assertEqual(result["incident"]["fallback_state"], "MISSING")
        self.assertEqual(result["incident"]["fallback_note"],
                         "Holding all status answers at the duty desk (fictional).")

    def test_closing_needs_an_acknowledged_recipient(self):
        incident = self.interrupt("current_status")["incident"]
        with self.assertRaises(ApiError) as ctx:
            self.close(incident)
        self.assertEqual(ctx.exception.code, "ALERT_UNACKNOWLEDGED")
        self.assertIn("duty_engineer",
                      ctx.exception.body("x")["groups"])

    def test_email_never_counts_as_acknowledgement(self):
        incident = self.interrupt("current_status")["incident"]
        with self.assertRaises(ApiError) as ctx:
            operations.acknowledge_alert(
                self.store, self.admin, incident["alerts"][0]["alert_id"],
                acknowledgement_ref="Mail seen (fictional)", method="email")
        self.assertEqual(ctx.exception.code, "ACK_CHANNEL_NOT_DIRECT")

    def test_a_person_who_is_not_the_recipient_cannot_acknowledge(self):
        incident = self.interrupt("current_status")["incident"]
        stranger = actor(self.store, NIKHIL)
        with self.assertRaises(ApiError) as ctx:
            operations.acknowledge_alert(
                self.store, stranger, incident["alerts"][0]["alert_id"],
                acknowledgement_ref="I saw it (fictional)", method="phone")
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "NOT_YOUR_ALERT")

    def test_acknowledging_twice_is_refused(self):
        incident = self.interrupt("current_status")["incident"]
        alert = incident["alerts"][0]
        operations.acknowledge_alert(self.store, self.admin, alert["alert_id"],
                                     acknowledgement_ref="Call-back (fictional)")
        with self.assertRaises(ApiError) as ctx:
            operations.acknowledge_alert(self.store, self.admin,
                                         alert["alert_id"],
                                         acknowledgement_ref="Again (fictional)")
        self.assertEqual(ctx.exception.code, "ALERT_ALREADY_ACKNOWLEDGED")

    def test_closing_reopens_reliance_and_needs_evidence(self):
        incident = self.interrupt("current_status")["incident"]
        self.acknowledge_all(incident)
        with self.assertRaises(ApiError) as ctx:
            operations.close_incident(self.store, self.admin,
                                      incident["incident_id"],
                                      closure_note="Fixed (fictional)",
                                      evidence_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        closed = self.close(incident)
        self.assertEqual(closed["incident"]["status"], "closed")
        self.assertEqual(closed["incident"]["closure_evidence_ref"],
                         "Restore note DEMO-RESTORE-1 (fictional).")
        self.assertFalse(closed["reliance"]["blocked"])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM operations_dependency_state")["n"], 0)
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_type="
            "'operations_incident'")]
        self.assertIn("OPERATIONS_DEPENDENCY_INTERRUPTED", actions)
        self.assertIn("OPERATIONS_INCIDENT_CLOSED", actions)
        # A new reliance action works again.
        from app import cases
        batch = cases.create_batch(self.store, self.admin, project_id=self.pid,
                                   opening_litres_raw="1 kL",
                                   opening_state="measured")
        self.assertTrue(batch["id"])

    def test_a_closed_incident_cannot_be_closed_again(self):
        incident = self.interrupt("current_status")["incident"]
        self.acknowledge_all(incident)
        self.close(incident)
        with self.assertRaises(ApiError) as ctx:
            self.close(incident)
        self.assertEqual(ctx.exception.code, "INCIDENT_NOT_OPEN")


class TestSignals(OperationsFixture):
    def hold(self):
        row = self.store.q1("SELECT id, batch_id, project_id FROM holds LIMIT 1")
        return tuple(row)

    def notice(self, conn, notice_id, *, hold, status, delivery, acknowledgement,
               age_minutes):
        old = (now_dt() - timedelta(minutes=age_minutes)).isoformat().replace(
            "+00:00", "Z")
        conn.execute(
            "INSERT INTO escalation_notices(id,hold_id,batch_id,project_id,"
            "notice_type,recipient_ref,channel,required_recipient,status,"
            "dispatch_status,delivery_status,acknowledgement_status,"
            "created_by_person,created_by_org,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (notice_id, hold[0], hold[1], hold[2], "direct_contact",
             "Duty desk (fictional)", "phone", 1, status, status, delivery,
             acknowledgement, FARAH, UTIL_ORG, old, old))
        return old
    def test_an_old_notice_makes_the_queue_breach_the_threshold(self):
        hold = self.hold()
        with self.store.tx() as conn:
            old = self.notice(conn, "NTF-QUEUE-1", hold=hold, status="queued",
                              delivery="pending", acknowledgement="pending",
                              age_minutes=11)
        signal = operations.queue_signal(self.store)
        self.assertEqual(signal["breaches"], 1)
        self.assertGreater(signal["oldest_seconds"], 600)
        self.assertEqual(signal["state"], "DEGRADED")
        self.assertEqual(self.check_state("task_queue")["state"], "DEGRADED")

    def test_two_breaching_queues_report_unavailable(self):
        hold = self.hold()
        with self.store.tx() as conn:
            old = self.notice(conn, "NTF-QUEUE-2", hold=hold, status="queued",
                              delivery="pending", acknowledgement="pending",
                              age_minutes=30)
            conn.execute(
                "INSERT INTO export_jobs(id,project_id,purpose,audience_json,"
                "profile,as_of_seq,cutoff_recorded_at,status,requested_by_person,"
                "requested_by_org,requested_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("EXP-JOB-QUEUE", self.pid, "AUDIT", "[]", "FULL", 0, old,
                 "queued", FARAH, UTIL_ORG, old))
        signal = operations.queue_signal(self.store)
        self.assertEqual(signal["breaches"], 2)
        self.assertEqual(signal["state"], "UNAVAILABLE")

    def test_an_expired_grant_is_shown_with_its_age(self):
        expired = (now_dt() - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO grants(id,organisation_id,person_id,project_id,role,"
                "actions_json,starts_at,expires_at,issuer_person_id,delegation_ref,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("GRT-EXPIRED-1", UTIL_ORG, MEERA, self.pid, "utility_reviewer",
                 json.dumps(["search"]),
                 (now_dt() - timedelta(days=30)).isoformat().replace("+00:00", "Z"),
                 expired, KABIR, "Delegation note DEMO-GRANT-1 (fictional)",
                 expired))
        signal = operations.grants_signal(self.store)
        self.assertEqual(signal["expired"], 1)
        self.assertEqual(signal["expired_past_grace"], 1)
        self.assertEqual(signal["items"][0]["grant_id"], "GRT-EXPIRED-1")
        self.assertEqual(signal["state"], "DEGRADED")
        self.assertEqual(self.check_state("grant_expiry")["state"], "DEGRADED")

    def test_a_failed_notification_and_an_overdue_ack_are_shown(self):
        hold = self.hold()
        with self.store.tx() as conn:
            old = self.notice(conn, "NTF-FAILED-1", hold=hold, status="failed",
                              delivery="failed", acknowledgement="pending",
                              age_minutes=120)
            self.notice(conn, "NTF-OVERDUE-1", hold=hold, status="sent",
                        delivery="delivered", acknowledgement="pending",
                        age_minutes=120)
            conn.execute(
                "INSERT INTO escalation_attempts(id,notice_id,attempt_no,channel,"
                "outcome,attempted_at,initiated_by_person,initiated_by_org,"
                "failure_reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("ATT-FAILED-1", "NTF-FAILED-1", 1, "phone", "no_answer", old,
                 FARAH, UTIL_ORG, "No answer", old))
        signal = operations.deliveries_signal(self.store)
        self.assertEqual(signal["failed_notices"], 1)
        self.assertEqual(signal["failed_attempts"], 1)
        self.assertEqual(signal["overdue_acknowledgements"], 1)
        self.assertEqual(signal["state"], "DEGRADED")
        self.assertEqual(self.check_state("notification_delivery")["state"],
                         "DEGRADED")

    def test_a_witnessed_sequence_beyond_the_copy_blocks_reliance(self):
        """An archive gap is the one archive condition that closes the gate."""
        journal = tempfile.NamedTemporaryFile(delete=False)
        journal.close()
        was = os.environ.get("BATCH_PASSPORT_RECEIPT_JOURNAL")
        os.environ["BATCH_PASSPORT_RECEIPT_JOURNAL"] = journal.name
        try:
            local_head = self.store.q1(
                "SELECT COALESCE(MAX(seq),0) AS n FROM audit_events")["n"]
            body = {"receipt_ref": "RCP-GAP-1", "kind": "COMMIT_BOUNDARY",
                    "subject_id": "gap", "subject_digest": "", "object_key": "",
                    "object_digest": "", "object_bytes": None, "detail": {},
                    "audit_seq": local_head + 5, "committed_at": now_iso(),
                    "issued_by_person": FARAH, "issued_by_org": "ORG-EPC-DEMO",
                    "previous_receipt_digest": "GENESIS"}
            payload = {**body,
                       "receipt_digest": sha256_hex(canonical_json(body))}
            with open(journal.name, "w", encoding="utf-8") as handle:
                handle.write(canonical_json(payload).decode("utf-8") + "\n")
            with self.store.tx() as conn:
                conn.execute(
                    "INSERT INTO recovery_receipt_mirror(receipt_ref,kind,"
                    "subject_id,audit_seq,committed_at,issued_by_person,"
                    "issued_by_org,receipt_digest,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    ("RCP-GAP-1", "COMMIT_BOUNDARY", "gap", local_head + 5,
                     now_iso(), FARAH, "ORG-EPC-DONATE", "x" * 64, now_iso()))
            signal = operations.archive_signal(self.store)
            self.assertEqual(signal["state"], "UNAVAILABLE")
            self.assertEqual(signal["missing_sequences"], 5)
            self.assertEqual(self.check_state("sequence_witness")["state"],
                             "UNAVAILABLE")
            self.assertTrue(operations.reliance_block(self.store)["blocked"])
            from app import cases
            with self.assertRaises(ApiError) as ctx:
                cases.create_batch(self.store, self.admin, project_id=self.pid,
                                   opening_litres_raw="1 kL",
                                   opening_state="measured")
            self.assertEqual(ctx.exception.code, "DEPENDENCY_UNAVAILABLE")
        finally:
            if was is None:
                os.environ.pop("BATCH_PASSPORT_RECEIPT_JOURNAL", None)
            else:
                os.environ["BATCH_PASSPORT_RECEIPT_JOURNAL"] = was
            os.unlink(journal.name)

    def test_a_broken_chain_is_unavailable_with_its_break_point(self):
        journal = tempfile.NamedTemporaryFile(delete=False, mode="w",
                                             encoding="utf-8")
        was = os.environ.get("BATCH_PASSPORT_RECEIPT_JOURNAL")
        os.environ["BATCH_PASSPORT_RECEIPT_JOURNAL"] = journal.name
        body = {"receipt_ref": "RCP-BROKEN-1", "kind": "COMMIT_BOUNDARY",
                "subject_id": "x", "audit_seq": 1, "committed_at": now_iso(),
                "previous_receipt_digest": "GENESIS"}
        payload = {**body, "receipt_digest": "0" * 64}
        journal.write(canonical_json(payload).decode("utf-8") + "\n")
        journal.close()
        try:
            signal = operations.archive_signal(self.store)
            self.assertFalse(signal["chain_ok"])
            self.assertEqual(signal["state"], "UNAVAILABLE")
            self.assertIn("chain is broken", signal["detail"])
        finally:
            if was is None:
                os.environ.pop("BATCH_PASSPORT_RECEIPT_JOURNAL", None)
            else:
                os.environ["BATCH_PASSPORT_RECEIPT_JOURNAL"] = was
            os.unlink(journal.name)

    def test_the_snapshot_carries_every_signal_and_a_readable_summary(self):
        snapshot = self.snapshot()
        for key in ("checked_at", "checks", "unavailable_checks",
                    "degraded_checks", "reliance", "signals", "contacts",
                    "fallbacks", "incidents", "alerts", "targets", "summary",
                    "state"):
            self.assertIn(key, snapshot)
        for key in ("queue", "archive", "grants", "deliveries", "roster"):
            self.assertIn(key, snapshot["signals"])
        self.assertIn("new reliance", snapshot["summary"])
        self.assertIn("expired grant(s)", snapshot["summary"])
        self.assertEqual(snapshot["targets"]["queue_threshold_seconds"], 300)
        self.assertEqual(snapshot["targets"]["ack_overdue_minutes"], 30)
        self.assertEqual(snapshot["contacts"]["uncovered"], [])


class TestCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "ops.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = operations._cli(list(argv) + ["--db", self.db])
        return code, out.getvalue(), err.getvalue()

    def test_status_prints_the_checks_and_the_reliance_state(self):
        code, out, _ = self.run_cli("status")
        self.assertIn(code, (0, 4))
        self.assertIn("reliance:", out)
        self.assertIn("Authoritative current-status check", out)
        self.assertIn("queue:", out)
        self.assertIn("archive:", out)
        self.assertIn("grants:", out)
        self.assertIn("deliveries:", out)
        self.assertIn("roster:", out)

    def test_interrupt_prints_each_alert_and_the_blocked_gate(self):
        code, out, _ = self.run_cli("interrupt", "current_status",
                                    "--severity", "1")
        self.assertEqual(code, 0)
        self.assertIn("INTERRUPTED current_status", out)
        self.assertIn("Duty engineer (staffed shift)", out)
        self.assertIn("RELIANCE BLOCKED", out)
        self.assertIn("Authoritative current-status check", out)

    def test_close_and_acknowledge_round_trip(self):
        code, out, _ = self.run_cli("interrupt", "task_queue", "--severity", "2")
        self.assertEqual(code, 0)
        store = operations.Store(self.db)
        incident = operations.list_incidents(store, status="open")[0]
        for alert in incident["alerts"]:
            code, out, _ = self.run_cli("ack", alert["alert_id"],
                                        "--ack-ref", "Call-back (fictional)")
            self.assertEqual(code, 0, out)
        code, out, _ = self.run_cli("close", incident["incident_id"],
                                    "--closure-note", "Replayed (fictional)",
                                    "--evidence-ref", "Replay log (fictional)")
        self.assertEqual(code, 0, out)
        self.assertIn("reliance OPEN", out)

    def test_registry_lists_the_checks(self):
        code, out, _ = self.run_cli("registry")
        self.assertEqual(code, 0)
        self.assertIn("receipt_journal", out)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
