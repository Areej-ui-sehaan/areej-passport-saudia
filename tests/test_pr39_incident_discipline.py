"""PR-39/A20: the assessment, the applicable retention, disclosure and enforcement.

The clock arithmetic is tested in ``test_pr39_incidents``; this file tests the
things A20 presumes but does not spell out — that somebody decided the incident
*qualifies*, that the retention which applied is the version that applied and not
today's declaration, that a reader only sees what their role may see, and that
preservation blocks a disposal rather than merely describing one.
"""
import json
import os
import tempfile
import unittest

from app import incidents
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA, ROHAN
from tests.support import actor, project_id, seeded_store
from tests import clock

NOTICED = "2026-12-27T14:00:00+05:30"


class DisciplineFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)        # EPC org admin
        self.records = actor(self.store, KABIR)      # utility records officer
        self.officer = actor(self.store, MEERA)      # utility decision officer
        self.pid = project_id(self.store)

    def raise_cyber(self, **kw):
        kw.setdefault("kind", "cyber")
        kw.setdefault("noticed_at", NOTICED)
        kw.setdefault("project_id", self.pid)
        return incidents.raise_incident(self.store, self.admin, **kw)

    def raise_environmental(self, **kw):
        kw.setdefault("kind", "environmental")
        kw.setdefault("noticed_at", NOTICED)
        kw.setdefault("project_id", self.pid)
        return incidents.raise_incident(self.store, self.admin, **kw)

    def qualify(self, incident, **kw):
        kw.setdefault("state", "QUALIFYING")
        kw.setdefault("criteria", ["UNAUTHORISED_ACCESS"])
        kw.setdefault("basis_ref", "CERT-In advisory AD-1 (fictional).")
        return incidents.qualify_incident(self.store, self.admin,
                                         incident["incident_id"], **kw)

    def notify(self, incident, **kw):
        kw.setdefault("notification_ref", "Portal ref F-30 (fictional)")
        kw.setdefault("channel", "portal")
        return incidents.notify_incident(self.store, self.admin,
                                         incident["incident_id"], **kw)

    def close(self, incident, **kw):
        kw.setdefault("closure_ref", "Closure CN-30 (fictional)")
        return incidents.close_incident(self.store, self.admin,
                                        incident["incident_id"], **kw)


class TestQualification(DisciplineFixture):
    def test_an_incident_starts_undetermined_and_says_so(self):
        incident = self.raise_cyber()
        self.assertEqual(incident["qualification_state"], "UNDETERMINED")
        self.assertFalse(incident["qualifying"])
        view = incidents.snapshot(self.store, at=NOTICED)
        row = next(item for item in view["clocks"]
                   if item["incident_id"] == incident["incident_id"])
        self.assertEqual(row["qualification_flag"], "NOT_YET_ASSESSED")
        self.assertEqual(view["unassessed_incidents"], [incident["incident_id"]])

    def test_a_qualifying_assessment_names_its_criterion(self):
        incident = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            self.qualify(incident, criteria=[])
        self.assertEqual(ctx.exception.code, "CRITERION_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            self.qualify(incident, criteria=["THE_VIBES_WERE_OFF"])
        self.assertEqual(ctx.exception.code, "CRITERION_UNKNOWN")
        qualified = self.qualify(incident, criteria=["UNAUTHORISED_ACCESS",
                                                    "THIRD_PARTY_DEPENDENCY"])
        self.assertEqual(qualified["qualification_state"], "QUALIFYING")
        self.assertTrue(qualified["qualifying"])
        self.assertEqual(qualified["criteria"],
                         ["THIRD_PARTY_DEPENDENCY", "UNAUTHORISED_ACCESS"])

    def test_a_determination_never_moves_the_deadline(self):
        incident = self.raise_cyber()
        qualified = self.qualify(incident)
        self.assertEqual(qualified["due_at"], incident["due_at"])
        self.assertEqual(qualified["noticed_at"], incident["noticed_at"])
        self.assertEqual(qualified["clock_hours"], 6.0)

    def test_no_duty_needs_a_basis_and_cannot_be_undetermined(self):
        incident = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            self.qualify(incident, state="NOT_QUALIFYING", criteria=[],
                         basis_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.qualify(incident, state="UNDETERMINED", criteria=[],
                         basis_ref="Because (fictional).")
        self.assertEqual(ctx.exception.code, "BASIS_ON_UNDETERMINED")
        decided = self.qualify(
            incident, state="NOT_QUALIFYING", criteria=[],
            basis_ref="Mailbox rule blocked it; no incident (fictional).")
        self.assertEqual(decided["qualification_state"], "NOT_QUALIFYING")
        self.assertEqual(decided["qualification_basis_ref"],
                         "Mailbox rule blocked it; no incident (fictional).")

    def test_the_history_keeps_every_assessment(self):
        incident = self.raise_cyber()
        self.qualify(incident, state="NOT_QUALIFYING", criteria=[],
                     basis_ref="Initial triage said no (fictional).")
        self.qualify(incident, state="QUALIFYING",
                     criteria=["DATA_LOSS_OR_ALTERATION"],
                     basis_ref="Log review changed it (fictional).")
        history = incidents.qualification_history(self.store,
                                                  incident["incident_id"])
        self.assertEqual([row["state"] for row in history],
                         ["NOT_QUALIFYING", "QUALIFYING"])
        current = incidents.get_incident(self.store, incident["incident_id"])
        self.assertEqual(current["qualification_state"], "QUALIFYING")

    def test_a_closed_incident_is_not_re_assessed(self):
        incident = self.raise_cyber()
        self.qualify(incident)
        self.notify(incident)
        self.close(incident)
        with self.assertRaises(ApiError) as ctx:
            self.qualify(incident)
        self.assertEqual(ctx.exception.code, "INCIDENT_NOT_OPEN")

    def test_only_a_no_duty_assessment_replaces_a_notification(self):
        unassessed = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            self.close(unassessed)
        self.assertEqual(ctx.exception.code, "NOTIFICATION_MISSING")
        self.assertIn("RECORD_A_NOT_QUALIFYING_ASSESSMENT",
                      ctx.exception.next_actions)
        # A no-duty determination allows the closure, and says why.
        decided = self.raise_cyber()
        self.qualify(decided, state="NOT_QUALIFYING", criteria=[],
                     basis_ref="Spam campaign, no compromise (fictional).")
        closed = self.close(decided, closure_ref="Closure CN-31 (fictional)")
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["closure_kind"], "NO_DUTY")
        self.assertEqual(closed["notified_at"], None)
        payloads = [json.loads(row["payload_json"]) for row in
                    self.store.q("SELECT payload_json FROM audit_events WHERE "
                                 "action='INCIDENT_CLOSED'")]
        self.assertEqual(payloads[-1]["closure_kind"], "NO_DUTY")
        self.assertEqual(payloads[-1]["qualification_state"], "NOT_QUALIFYING")
        self.assertTrue(self.store.verify_chain())

    def test_qualifying_does_not_excuse_the_notification(self):
        incident = self.raise_cyber()
        self.qualify(incident)
        with self.assertRaises(ApiError) as ctx:
            self.close(incident)
        self.assertEqual(ctx.exception.code, "NOTIFICATION_MISSING")


class TestOneWorkflowCannotCloseTheOther(DisciplineFixture):
    def test_the_two_clocks_are_two_rows_with_two_dues(self):
        cyber = self.raise_cyber()
        environmental = self.raise_environmental()
        self.assertNotEqual(cyber["incident_id"], environmental["incident_id"])
        self.assertEqual(cyber["due_at"], "2026-12-27T14:30:00Z")   # 20:00 IST
        self.assertEqual(environmental["due_at"], environmental["noticed_at"])
        self.assertTrue(environmental["immediate"])

    def test_closing_the_cyber_incident_leaves_the_notice_exactly_as_it_was(self):
        cyber = self.raise_cyber()
        environmental = self.raise_environmental()
        self.qualify(cyber)
        self.notify(cyber)
        closed = self.close(cyber)
        self.assertEqual(closed["still_open"], [environmental["incident_id"]])
        untouched = next(item for item in closed["other_workflows_untouched"]
                         if item["incident_id"] == environmental["incident_id"])
        self.assertEqual(untouched["status"], "open")
        self.assertEqual(untouched["due_at"], environmental["due_at"])
        after = incidents.get_incident(self.store, environmental["incident_id"])
        self.assertEqual(after["status"], "open")
        self.assertIsNone(after["notified_at"])
        self.assertIsNone(after["closed_at"])

    def test_assessing_one_kind_does_not_assess_the_other(self):
        cyber = self.raise_cyber()
        environmental = self.raise_environmental()
        self.qualify(cyber)
        after = incidents.get_incident(self.store, environmental["incident_id"])
        self.assertEqual(after["qualification_state"], "UNDETERMINED")

    def test_the_environmental_clock_is_never_given_a_window(self):
        environmental = self.raise_environmental()
        self.assertIsNone(environmental["clock_hours"])
        view = incidents.clock_view(self.store, at=NOTICED)
        row = next(item for item in view["items"]
                   if item["incident_id"] == environmental["incident_id"])
        self.assertEqual(row["remaining_seconds"], 0)
        self.assertEqual(row["state"], "DUE_NOW")
        self.assertEqual(row["due_in"], "due now")
        self.assertEqual(view["workflows"]["environmental"]["clock_hours"], None)
        self.assertTrue(view["workflows"]["environmental"]["immediate"])


class TestApplicableRetention(DisciplineFixture):
    def test_a_declaration_is_versioned_and_dated(self):
        updated = incidents.declare_log_obligation(
            self.store, self.admin, log_class="security_log", days=365,
            basis_ref="Revised note SL-3 (fictional).",
            effective_from="2026-06-01T00:00:00+05:30")
        self.assertEqual(updated["version"], 2)
        self.assertEqual(updated["effective_from"], "2026-05-31T18:30:00Z")
        history = incidents.retention_history(self.store, "security_log")
        self.assertEqual([row["version"] for row in history], [1, 2])
        self.assertEqual([row["days"] for row in history], [180, 365])
        # The version that applies is resolved by date, not by "latest written".
        before = incidents.log_obligation_at(self.store, "security_log",
                                             "2026-03-01T00:00:00+05:30")
        self.assertEqual((before["days"], before["version"]), (180, 1))
        after = incidents.log_obligation_at(self.store, "security_log", NOTICED)
        self.assertEqual((after["days"], after["version"]), (365, 2))
        self.assertEqual(after["resolution"], "IN_FORCE_AT_INSTANT")

    def test_a_declaration_cannot_take_effect_in_the_future(self):
        with self.assertRaises(ApiError) as ctx:
            incidents.declare_log_obligation(
                self.store, self.admin, log_class="access_log", days=90,
                basis_ref="Later note AL-2 (fictional).",
                effective_from=clock.instant(days=clock.YEAR * 3))
        self.assertEqual(ctx.exception.code, "EFFECTIVE_IN_FUTURE")

    def test_a_later_declaration_cannot_move_a_window_that_has_started(self):
        incident = self.raise_cyber()
        before = incidents.preservation(self.store, at=NOTICED)
        windows = {c["log_class"]: c["until"] for item in before["items"]
                   if item["incident_id"] == incident["incident_id"]
                   for c in item["classes"]}
        incidents.declare_log_obligation(
            self.store, self.admin, log_class="security_log", days=30,
            basis_ref="Shortened note SL-4 (fictional).")
        after = incidents.preservation(self.store, at=NOTICED)
        again = {c["log_class"]: c["until"] for item in after["items"]
                 if item["incident_id"] == incident["incident_id"]
                 for c in item["classes"]}
        self.assertEqual(windows, again)
        self.assertEqual(again["security_log"], "2027-06-25T08:30:00Z")  # +180d
        # The incident records the version it relied on, and the new version is
        # in the register without rewriting the incident.
        recorded = {item["log_class"]: item
                    for item in incident["preserved_obligations"]}
        self.assertEqual(recorded["security_log"]["version"], 1)
        self.assertEqual(incident["preserved_obligations"][0]["resolution"],
                         "IN_FORCE_AT_INSTANT")

    def test_preservation_outlives_the_incident(self):
        incident = self.raise_cyber()
        self.qualify(incident)
        self.notify(incident)
        self.close(incident)
        kept = incidents.preservation(self.store, at="2027-01-01T00:00:00Z")
        item = next(row for row in kept["items"]
                    if row["incident_id"] == incident["incident_id"])
        self.assertEqual(item["incident_status"], "closed")
        self.assertTrue(all(c["state"] == "ACTIVE" for c in item["classes"]))
        self.assertTrue(kept["active"])
        # And once the window closes, the class is no longer preserved.
        later = incidents.preservation(self.store, at="2028-01-01T00:00:00Z")
        item = next(row for row in later["items"]
                    if row["incident_id"] == incident["incident_id"])
        self.assertTrue(all(c["state"] == "WINDOW_CLOSED" for c in item["classes"]))


class TestPreservationIsEnforced(DisciplineFixture):
    def test_disposal_is_refused_while_an_incident_preserves_the_class(self):
        incident = self.raise_cyber()
        with self.assertRaises(ApiError) as ctx:
            incidents.request_log_disposal(
                self.store, self.records, log_class="security_log",
                basis_ref="Routine clear-out (fictional).")
        self.assertEqual(ctx.exception.code, "PRESERVATION_ACTIVE")
        self.assertEqual(ctx.exception.status, 422)
        blocking = ctx.exception.extra["blocking_incidents"]
        self.assertEqual([b["incident_id"] for b in blocking],
                         [incident["incident_id"]])
        self.assertTrue(blocking[0]["until"])
        # The attempt is recorded, refused or not.
        rows = incidents.log_disposals(self.store, log_class="security_log")
        self.assertEqual([row["outcome"] for row in rows], ["REFUSED"])
        self.assertEqual(json.loads(rows[0]["blocking_json"])[0]["incident_id"],
                         incident["incident_id"])

    def test_disposal_is_allowed_once_every_window_has_closed(self):
        self.raise_cyber()
        out = incidents.request_log_disposal(
            self.store, self.records, log_class="security_log",
            basis_ref="Window closed (fictional).",
            at="2028-01-01T00:00:00Z")
        self.assertEqual(out["outcome"], "TAKEN")
        self.assertEqual(out["blocking_incidents"], [])
        self.assertEqual([row["outcome"] for row in
                          incidents.log_disposals(self.store)],
                         ["TAKEN"])

    def test_a_disposal_needs_a_basis_a_known_class_and_the_authority(self):
        with self.assertRaises(ApiError) as ctx:
            incidents.request_log_disposal(self.store, self.records,
                                           log_class="security_log",
                                           basis_ref="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            incidents.request_log_disposal(self.store, self.records,
                                           log_class="shed_log",
                                           basis_ref="Fictional.")
        self.assertEqual(ctx.exception.code, "LOG_CLASS_UNKNOWN")
        reporter = actor(self.store, ROHAN)
        with self.assertRaises(ApiError) as ctx:
            incidents.request_log_disposal(self.store, reporter,
                                           log_class="security_log",
                                           basis_ref="Fictional.")
        self.assertIn(ctx.exception.code, {"OUT_OF_SCOPE", "RELIANCE_BLOCKED"})


class TestRoleBasedDisclosure(DisciplineFixture):
    def test_the_owner_sees_everything_and_the_reporter_sees_the_clock(self):
        incident = self.raise_cyber(note="Phishing mail (fictional).")
        self.qualify(incident)
        full = incidents.disclose_incident(self.store, self.admin,
                                           incident["incident_id"])
        self.assertTrue(full["complete"])
        self.assertEqual(full["redactions"], [])
        self.assertEqual(full["note"], "Phishing mail (fictional).")

        reporter = actor(self.store, ROHAN)   # utility reviewer: clock + assessment
        narrow = incidents.disclose_incident(self.store, reporter,
                                             incident["incident_id"])
        self.assertFalse(narrow["complete"])
        self.assertEqual(narrow["role_classes"], ["ASSESSMENT", "PUBLIC_CLOCK"])
        self.assertNotIn("note", narrow)
        self.assertNotIn("notification_ref", narrow)
        withheld = {item["field_class"]: item for item in narrow["redactions"]}
        self.assertIn("NOTE", withheld)
        self.assertIn("personal data", withheld["NOTE"]["reason"])
        self.assertIn("records_officer", withheld["NOTE"]["visible_to"])
        self.assertIn("incident_id", narrow)

    def test_a_role_with_no_incident_classes_is_refused_the_read(self):
        incident = self.raise_cyber()
        support = actor(self.store, self.admin.person_id)
        support.roles = {"support"}
        with self.assertRaises(ApiError) as ctx:
            incidents.disclose_incident(self.store, support,
                                        incident["incident_id"])
        self.assertEqual(ctx.exception.code, "OUT_OF_SCOPE")

    def test_one_organisations_incident_is_not_another_ones_reading(self):
        incident = incidents.raise_incident(self.store, self.admin, kind="cyber",
                                            noticed_at=NOTICED,
                                            note="No project (fictional).")
        self.assertEqual(incident["organisation_id"], "ORG-EPC-DEMO")
        with self.assertRaises(ApiError) as ctx:
            incidents.disclose_incident(self.store, self.records,
                                        incident["incident_id"])
        self.assertEqual(ctx.exception.status, 404)
        listed = incidents.list_incidents(self.store, actor=self.records)
        self.assertEqual([row["incident_id"] for row in listed], [])
        own = incidents.list_incidents(self.store, actor=self.admin)
        self.assertEqual([row["incident_id"] for row in own],
                         [incident["incident_id"]])

    def test_the_listing_says_which_classes_it_withheld(self):
        incident = self.raise_cyber(note="Phishing mail (fictional).")
        listed = incidents.list_incidents(self.store, actor=self.officer)
        row = next(item for item in listed
                   if item["incident_id"] == incident["incident_id"])
        self.assertEqual(row["withheld_classes"], [])
        reporter = actor(self.store, ROHAN)
        narrow = incidents.list_incidents(self.store, actor=reporter)
        row = next(item for item in narrow
                   if item["incident_id"] == incident["incident_id"])
        self.assertIn("NOTE", row["withheld_classes"])

    def test_the_rule_is_available_as_data(self):
        matrix = incidents.disclosure_matrix()
        self.assertIn("PUBLIC_CLOCK", matrix["classes"])
        self.assertEqual(matrix["roles"]["field_reporter"], ["PUBLIC_CLOCK"])
        self.assertEqual(len(matrix["roles"]["records_officer"]), 5)
        self.assertIn("reason", "" if not matrix["reasons"] else "reason")

    def test_the_clock_view_is_scoped_to_the_reader(self):
        on_project = self.raise_cyber()
        off_project = incidents.raise_incident(
            self.store, self.admin, kind="environmental", noticed_at=NOTICED,
            note="No project attached (fictional).")
        scoped = incidents.snapshot(self.store, at=NOTICED, actor=self.records)
        self.assertTrue(scoped["disclosure"]["scoped_to_actor"])
        listed = [item["incident_id"] for item in scoped["clocks"]]
        # A party to the project sees the incident about their case, and only
        # that one: the organisation-level incident belongs elsewhere.
        self.assertIn(on_project["incident_id"], listed)
        self.assertNotIn(off_project["incident_id"], listed)
        system = incidents.snapshot(self.store, at=NOTICED)
        self.assertFalse(system["disclosure"]["scoped_to_actor"])
        self.assertEqual(len(system["clocks"]), 2)


class TestMinimisationAtCollection(DisciplineFixture):
    def test_a_note_with_personal_data_is_refused_and_not_echoed(self):
        with self.assertRaises(ApiError) as ctx:
            self.raise_cyber(note="Reporter is asha.preparer@epc.example.")
        error = ctx.exception
        self.assertEqual(error.code, "NOTE_NOT_MINIMAL")
        self.assertEqual(error.extra["matched_classes"], ["EMAIL_ADDRESS"])
        self.assertNotIn("asha.preparer", error.message)
        with self.assertRaises(ApiError) as ctx:
            self.raise_cyber(note="Call the site on 9876543210.")
        self.assertEqual(ctx.exception.extra["matched_classes"], ["PHONE_NUMBER"])
        self.assertEqual(incidents.list_incidents(self.store), [])

    def test_a_clean_note_is_kept_and_a_closure_note_is_scanned_too(self):
        incident = self.raise_cyber(note="Mailbox isolated (fictional).")
        self.assertEqual(incident["note"], "Mailbox isolated (fictional).")
        self.qualify(incident)
        self.notify(incident)
        with self.assertRaises(ApiError) as ctx:
            self.close(incident, note="Closing; token bearer abcdefgh1234")
        self.assertEqual(ctx.exception.code, "NOTE_NOT_MINIMAL")
        closed = self.close(incident, note="Closed with a reference (fictional).")
        self.assertEqual(closed["status"], "closed")

    def test_the_scan_reports_the_collection_rules_it_enforces(self):
        scan = incidents.minimisation_scan(self.store)
        self.assertEqual(scan["state"], "MINIMAL")
        self.assertEqual(len(scan["forbidden_fields"]) > 0, True)


class TestDpdpVersions(DisciplineFixture):
    def test_a_later_commencing_version_does_not_remove_todays_obligation(self):
        original = self.store.q1(
            "SELECT * FROM data_protection_provisions "
            "WHERE provision_ref='dpdp.8.6'")
        incidents.declare_provision(
            self.store, self.admin, provision_ref="dpdp.8.6",
            title="Breach notification (amended)", version="v1.1",
            basis_ref="Amendment note DP-9 (fictional).",
            commenced_on="2027-06-01T00:00:00+05:30",
            supersedes_id=original["id"])
        incident = self.raise_cyber()
        self.assertEqual(incident["provision_state"], "IN_FORCE")
        self.assertEqual(incident["provision_version"], "v1.0")
        # Once the amendment commences, the incident raised then records it.
        later = incidents.raise_incident(
            self.store, self.admin, kind="cyber", project_id=self.pid,
            noticed_at=NOTICED, note="After the amendment (fictional).")
        state = incidents._provision_state(self.store, "cyber",
                                           "2027-07-01T00:00:00+05:30")
        self.assertEqual(state, ("dpdp.8.6", "IN_FORCE", "v1.1"))
        self.assertEqual(later["provision_state"], "IN_FORCE")

    def test_versions_order_by_number_not_by_text(self):
        self.assertEqual(incidents._version_key("v1.10") > incidents._version_key("v1.9"),
                         True)
        self.assertEqual(incidents._version_key("2"), (2,))


class TestTheA20Replay(DisciplineFixture):
    def test_the_replay_reproduces_every_clause(self):
        result = incidents.a20_replay(self.store)
        self.assertEqual(result["cyber"]["due_ist"], "2026-12-27 20:00 IST")
        self.assertEqual(result["noticed"]["ist"], "2026-12-27 14:00 IST")
        self.assertEqual(result["environmental"]["due_ist"],
                         "2026-12-27 14:00 IST")
        self.assertTrue(result["environmental"]["immediate"])
        self.assertEqual(result["qualified"]["qualification_state"], "QUALIFYING")
        self.assertFalse(result["notified"]["late"])
        self.assertIn(result["environmental"]["incident_id"],
                      result["closed"]["still_open"])
        self.assertEqual(result["close_without_duty_refused"]["code"],
                         "NOTIFICATION_MISSING")
        self.assertEqual(result["disposal_blocked"]["code"], "PRESERVATION_ACTIVE")
        self.assertTrue(result["after_close"]["workflows"]["environmental"]["immediate"])
        self.assertEqual(result["after_close"]["workflows"]["cyber"]["open"], 0)

    def run_cli(self, *argv, db):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = incidents._cli(list(argv) + ["--db", db])
        return code, out.getvalue()

    def test_the_command_line_replays_it_and_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = self.run_cli("a20", db=os.path.join(tmp, "a.db"))
        self.assertEqual(code, 0)
        self.assertIn("cyber          due 2026-12-27 20:00 IST", out)
        self.assertIn("immediate", out)

    def test_the_command_line_qualifies_and_refuses_a_disposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "q.db")
            code, out = self.run_cli("raise", "--kind", "cyber", db=db)
            self.assertEqual(code, 0)
            incident_id = json.loads(out)["incident_id"]
            self.assertTrue(incident_id.startswith("INC"))
            code, out = self.run_cli("disposal", "--ref",
                                     "Clear-out (fictional).", db=db)
            # security_log is preserved by the incident just raised.
            self.assertEqual(code, 2)
            code, out = self.run_cli("status", db=db)
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
