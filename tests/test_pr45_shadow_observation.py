"""PR-45, G4: the shadow observation — the running arrangements, observed.

Seven claims are under test, one per item.

First, **A20's clocks**: every incident kind keeps a clock of its own, an incident
that was qualified is not read as "no duty", an incident nobody has qualified is
not read as "no duty" either, and an incident past its deadline is overdue on the
record rather than a quiet line.

Second, **A21's receipt**: it renders in every supported locale, offline withdraws
every permission indicator, and the duty contact is found at an hour when nobody
is staffed.

Third, **the contact drill**: an attestation is only evidence while it is inside
its window, a drill names who performed it and who approved it, and an empty
roster is a gap rather than a reason not to look.

Fourth, **the notification clocks**: the duties in force and the clock each kind
keeps, with a raised incident using the clock for its own kind.

Fifth, **language comprehension**: every supported locale renders the whole
receipt screen, and an unsupported locale is refused rather than half translated.

Sixth, **availability fallback**: every dependency has a declared instruction that
was drilled, passed, and has not lapsed.

Seventh, **the unresolved issues register**: the open follow-up windows, incidents
and defects, each with the owner who can close it and the step that does.

G4 follows G2's rule rather than G3's: an item that examined nothing is *reported*
in `nothing_checked` and does not block the signature — an incident that has not
happened cannot be observed. An arrangement the observation watched fail does
block, and the refusal names the item and the owners who can close it.
"""
import json
import unittest

from unittest import mock

from app import (decision_record as dr, field, incidents, operations, projects,
                 reliability, shadow_observation as so)
from app.errors import ApiError
from app.seed import ASHA, FARAH, KABIR, MEERA, ROHAN
from app.util import iso_z, now_dt
from datetime import timedelta
from tests.support import seeded_store, project_id, actor


class ShadowObservationFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.officer = actor(self.store, MEERA)
        self.records = actor(self.store, KABIR)
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id LIMIT 1",
            (self.pid,))["id"]

    # -- observation ----------------------------------------------------
    def observe(self, project=None, **kw):
        return so.record_shadow_observation(
            self.store, self.admin, project_id=project or self.pid,
            batch_id=self.batch_id, **kw)

    def item(self, name, record=None):
        return (record or self.observe())["by_item"][name]

    def named(self, item, name):
        return [check for check in item["checks"] if check["name"] == name]

    def checks_of(self, item):
        return {check["name"]: check for check in item["checks"]}

    # -- the world ------------------------------------------------------
    def age_attestation(self, days=so.CONTACT_ATTESTATION_MAX_AGE_DAYS + 30,
                        group="security_lead"):
        contact = [row for row in operations.list_contacts(self.store)
                   if row["group_key"] == group][0]
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET attested_at=? WHERE id=?",
                         (iso_z(now_dt() - timedelta(days=days)),
                          contact["contact_id"]))
        return contact

    def raise_incident(self, kind="cyber", **kw):
        return incidents.raise_incident(
            self.store, self.officer, kind=kind, project_id=self.pid,
            note="Shadow-run incident (fictional)", notice_channel="phone", **kw)

    def walk_incident(self, kind="cyber", **kw):
        incident = self.raise_incident(kind=kind, **kw)
        incidents.qualify_incident(
            self.store, self.officer, incident["incident_id"],
            state="QUALIFYING", criteria=["UNAUTHORISED_ACCESS"],
            basis_ref="Duty assessment QA-1 (fictional)")
        incidents.notify_incident(
            self.store, self.officer, incident["incident_id"],
            notification_ref="Board notice BN-1 (fictional)")
        return incident

    def sign(self, gate="G4", who=None, role="org_admin", **kw):
        record_id = kw.pop("record_id", None)
        if record_id is None:
            record_id = self.observe()["record_id"]
        return dr.record_gate_evidence(
            self.store, who or self.admin, release_ref="REL-G4", gate=gate,
            items=list(dr.GATES[gate]["items"]),
            evidence_items=[{"item": item, "ref": record_id,
                             "kind": "shadow_observation_record"}
                            for item in dr.GATES[gate]["items"]],
            evidence_ref="G4 evidence (fictional)", signer_role=role,
            project_id=self.pid, **kw)


class TestTheSevenItems(ShadowObservationFixture):
    def test_the_items_are_the_gate_items_in_the_gate_order(self):
        self.assertEqual(so.G4_ITEMS, dr.GATES["G4"]["items"])
        self.assertEqual(len(so.G4_ITEMS), 7)

    def test_every_item_is_recorded_even_when_nothing_fails(self):
        record = self.observe()
        self.assertEqual([entry["item"] for entry in record["items"]],
                         list(so.G4_ITEMS))
        self.assertTrue(record["complete"])
        self.assertEqual(record["failing_items"], [])
        for entry in record["items"]:
            with self.subTest(item=entry["item"]):
                self.assertEqual(entry["verdict"], "PASS", entry["failed"])
                self.assertGreater(entry["checked"], 0)

    def test_the_verdicts_are_the_three_the_prd_allows(self):
        self.assertEqual(so.VERDICTS, ("PASS", "FAIL", "NOTHING_TO_CHECK"))
        self.assertEqual(
            so._verdict([so._check("never_ran", True, skipped=True)]),
            "NOTHING_TO_CHECK")
        self.assertEqual(
            so._verdict([so._check("ran", True),
                         so._check("never_ran", True, skipped=True)]), "PASS")
        self.assertEqual(so._verdict([so._check("ran", False)]), "FAIL")


class TestA20ObservesTheClocks(ShadowObservationFixture):
    def test_every_kind_keeps_a_clock_of_its_own(self):
        a20 = self.item("a20_result")
        self.assertEqual(a20["verdict"], "PASS", a20["failed"])
        for kind in incidents.CLOCKS:
            with self.subTest(kind=kind):
                self.assertTrue(self.named(a20, "each_incident_kind_keeps_its_own_clock")
                                and any(check["subject"] == kind
                                        for check in self.named(
                                            a20, "each_incident_kind_keeps_its_own_clock")))

    def test_the_retention_obligations_behind_the_logs_are_declared(self):
        a20 = self.item("a20_result")
        declared = self.checks_of(a20)[
            "the_retention_obligations_behind_the_logs_are_declared"]
        self.assertTrue(declared["ok"], declared["detail"])
        self.assertTrue(self.checks_of(a20)
                        ["each_retention_obligation_names_its_basis"]["ok"])

    def test_an_incident_that_was_never_raised_is_reported_not_counted(self):
        a20 = self.item("a20_result")
        walk = self.named(a20, "an_incident_has_been_raised_and_walked_through")
        self.assertEqual(len(walk), 1)
        self.assertTrue(walk[0]["skipped"])
        self.assertEqual(a20["verdict"], "PASS")
        self.assertEqual(a20["failed"], [])

    def test_an_undetermined_incident_is_not_read_as_no_duty(self):
        self.raise_incident()
        a20 = self.item("a20_result")
        self.assertEqual(a20["verdict"], "FAIL")
        self.assertIn("an_undetermined_incident_is_not_read_as_no_duty",
                      a20["failed"])
        refused = self.assertRaises(ApiError)
        with refused:
            so.g4_evidence(self.store, self.admin, self.pid)
        self.assertEqual(refused.exception.code, "G4_EVIDENCE_INCOMPLETE")
        self.assertIn("a20_result", refused.exception.extra["failing_items"])

    def test_an_incident_past_its_deadline_is_overdue_on_the_record(self):
        self.raise_incident(noticed_at=iso_z(now_dt() - timedelta(days=40)))
        a20 = self.item("a20_result")
        self.assertIn("no_open_incident_of_this_kind_is_overdue", a20["failed"])
        detail = [check["detail"] for check in self.named(
            a20, "no_open_incident_of_this_kind_is_overdue")
            if check["subject"] == "cyber"]
        self.assertIn("1 overdue", detail[0])

    def test_a_walked_through_incident_keeps_the_clock_for_its_kind(self):
        incident = self.walk_incident()
        clocks = self.item("applicable_notification_clocks")
        used = self.named(clocks, "a_raised_incident_uses_the_clock_for_its_kind")
        self.assertTrue(any(check["subject"] == incident["incident_id"]
                            for check in used))
        self.assertEqual(clocks["verdict"], "PASS", clocks["failed"])


class TestA21ObservesTheFieldReceipt(ShadowObservationFixture):
    def test_the_receipt_renders_in_every_supported_locale(self):
        a21 = self.item("a21_result")
        self.assertEqual(a21["verdict"], "PASS", a21["failed"])
        rendered = {check["subject"] for check in
                    self.named(a21, "the_receipt_renders_in_its_locale")}
        self.assertEqual(rendered, set(field.LOCALES))

    def test_offline_withdraws_every_permission_indicator(self):
        a21 = self.item("a21_result")
        withdrawn = self.checks_of(a21)["offline_withdraws_every_permission_indicator"]
        self.assertTrue(withdrawn["ok"])
        self.assertIn("offline 0", withdrawn["detail"])

    def test_the_duty_contact_is_found_at_an_unstaffed_hour(self):
        a21 = self.item("a21_result")
        found = self.checks_of(a21)["the_duty_contact_is_found_at_an_unstaffed_hour"]
        self.assertTrue(found["ok"], found["detail"])
        self.assertIn("staffed_now", found["detail"])
        channel = self.checks_of(a21)[
            "the_lookup_ends_with_a_channel_that_does_not_need_this_platform"]
        self.assertTrue(channel["ok"], channel["detail"])

    def test_a_project_with_no_case_says_so_rather_than_inventing_a_receipt(self):
        projects_rows = dr.create_from_template(
            self.store, self.admin,
            template=dr.structure_template(self.store, self.admin, self.pid),
            name="Second site (fictional)", programme="IN-MH-TTC-DEMO-2")
        record = so.record_shadow_observation(
            self.store, self.admin, project_id=projects_rows["project"]["id"])
        a21 = record["by_item"]["a21_result"]
        present = self.named(a21, "a_case_is_present")
        self.assertEqual(len(present), 1)
        self.assertTrue(present[0]["skipped"])
        self.assertEqual(a21["verdict"], "PASS", a21["failed"])


class TestTheContactDrill(ShadowObservationFixture):
    def test_an_attestation_outside_its_window_fails_the_drill(self):
        contact = self.age_attestation()
        drill = self.item("contact_drill")
        self.assertEqual(drill["verdict"], "FAIL")
        stale = self.named(drill, "the_attestation_is_within_its_window")
        self.assertTrue(any(check["subject"] == contact["contact_id"]
                            and not check["ok"] for check in stale))
        self.assertEqual(so.CONTACT_ATTESTATION_MAX_AGE_DAYS, 180)

    def test_repeating_the_drill_repairs_the_item(self):
        contact = self.age_attestation()
        self.assertEqual(self.item("contact_drill")["verdict"], "FAIL")
        operations.attest_contact(
            self.store, self.admin, contact["contact_id"],
            performed_by="Operations owner (fictional)", performed_at=None,
            expected="The duty number answers and names the security lead.",
            observed="Answered on the first ring; security lead named.",
            evidence_ref="Call log TEST-1 (fictional)",
            approver="Security owner (fictional)", release="pr-46")
        record = self.observe()
        self.assertEqual(record["by_item"]["contact_drill"]["verdict"], "PASS",
                         record["by_item"]["contact_drill"]["failed"])
        self.assertTrue(record["complete"])

    def test_a_roster_with_no_active_contact_fails_rather_than_passing_quietly(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET status='retired'")
        drill = self.item("contact_drill")
        self.assertEqual(drill["verdict"], "FAIL")
        self.assertIn("a_duty_contact_is_declared", drill["failed"])

    def test_a_drill_without_a_performer_or_approver_fails(self):
        contact = operations.list_contacts(self.store)[0]
        record = json.loads(self.store.q1(
            "SELECT test_record_json FROM operations_contacts WHERE id=?",
            (contact["contact_id"],))["test_record_json"])
        record.pop("approver")
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET test_record_json=? "
                         "WHERE id=?", (json.dumps(record), contact["contact_id"]))
        drill = self.item("contact_drill")
        self.assertIn("the_drill_names_who_performed_and_who_approved_it",
                      drill["failed"])


class TestTheNotificationClocks(ShadowObservationFixture):
    def test_a_notification_provision_is_in_force_and_named(self):
        clocks = self.item("applicable_notification_clocks")
        provision = self.checks_of(clocks)["a_notification_provision_is_in_force"]
        self.assertTrue(provision["ok"], provision["detail"])
        self.assertTrue(provision["refs"])

    def test_no_two_kinds_share_a_clock_by_accident(self):
        clocks = self.item("applicable_notification_clocks")
        distinct = self.checks_of(clocks)["no_two_kinds_share_a_clock_by_accident"]
        self.assertTrue(distinct["ok"], distinct["detail"])
        hours = [value for value in incidents.CLOCKS.values() if value is not None]
        self.assertEqual(len(hours), len(set(hours)))

    def test_an_incident_whose_deadline_was_moved_fails_the_clock_check(self):
        incident = self.raise_incident()
        with self.store.tx() as conn:
            conn.execute("UPDATE incident_clocks SET due_at=? WHERE id=?",
                         (iso_z(now_dt() + timedelta(hours=99)),
                          incident["incident_id"]))
        clocks = self.item("applicable_notification_clocks")
        self.assertEqual(clocks["verdict"], "FAIL")
        self.assertIn("a_raised_incident_uses_the_clock_for_its_kind",
                      clocks["failed"])


class TestLanguageComprehension(ShadowObservationFixture):
    def test_every_required_locale_is_in_the_catalogue(self):
        language = self.item("language_comprehension")
        self.assertEqual(language["verdict"], "PASS", language["failed"])
        for locale in so.REQUIRED_LOCALES:
            with self.subTest(locale=locale):
                self.assertIn(locale, field.catalogue_report()["locales"])

    def test_a_missing_key_fails_the_locale_rather_than_falling_back(self):
        broken = {key: dict(translations) for key, translations
                  in field.STRINGS.items()}
        broken["not_authority"]["mr-IN"] = ""
        with mock.patch.object(field, "STRINGS", broken):
            language = self.item("language_comprehension")
        self.assertEqual(language["verdict"], "FAIL")
        self.assertIn("every_screen_key_renders_in_the_locale", language["failed"])

    def test_an_unsupported_locale_is_refused_rather_than_half_translated(self):
        language = self.item("language_comprehension")
        refused = self.checks_of(language)[
            "an_unsupported_locale_is_refused_rather_than_half_translated"]
        self.assertTrue(refused["ok"])
        with self.assertRaises(ApiError) as caught:
            field.strings("ta-IN")
        self.assertEqual(caught.exception.code, "LOCALE_UNSUPPORTED")


class TestAvailabilityFallback(ShadowObservationFixture):
    def test_every_dependency_has_a_declared_tested_fallback(self):
        fallbacks = self.item("availability_fallback")
        self.assertEqual(fallbacks["verdict"], "PASS", fallbacks["failed"])
        declared = self.named(fallbacks, "a_fallback_is_declared_for_every_dependency")
        self.assertEqual({check["subject"] for check in declared},
                         {entry["key"] for entry in operations.registry()})

    def test_a_fallback_whose_drill_has_lapsed_fails(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_fallbacks SET expires_at=?",
                         (iso_z(now_dt() - timedelta(days=1)),))
        fallbacks = self.item("availability_fallback")
        self.assertEqual(fallbacks["verdict"], "FAIL")
        self.assertIn("the_drill_is_current", fallbacks["failed"])
        blocking = self.checks_of(fallbacks)[
            "every_dependency_that_blocks_reliance_has_a_current_fallback"]
        self.assertFalse(blocking["ok"])
        self.assertIn("database=STALE", blocking["detail"])

    def test_a_fallback_that_never_passed_its_drill_fails(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_fallbacks SET outcome='FAILED'")
        fallbacks = self.item("availability_fallback")
        self.assertIn("the_drill_passed", fallbacks["failed"])


class TestTheUnresolvedIssuesRegister(ShadowObservationFixture):
    def test_an_open_follow_up_window_is_listed_with_its_owner(self):
        register = self.item("unresolved_issues_register")
        self.assertEqual(register["verdict"], "PASS", register["failed"])
        window = [entry for entry in register["detail"]["entries"]
                  if entry["kind"] == "follow_up_window"][0]
        self.assertEqual(window["owner_person_id"], ROHAN)
        self.assertTrue(window["review_at"])
        self.assertTrue(window["review_step"])
        self.assertEqual(register["detail"]["count"], len(register["detail"]["entries"]))

    def test_an_open_dependency_incident_is_listed_with_the_owner_who_opened_it(self):
        incident = operations.interrupt(
            self.store, self.admin, "export_assembler", severity=1,
            summary="The assembler stopped answering (fictional)")
        register = self.item("unresolved_issues_register")
        entry = [item for item in register["detail"]["entries"]
                 if item["ref"] == incident["incident"]["incident_id"]][0]
        self.assertEqual(entry["kind"], "operations_incident")
        self.assertEqual(entry["owner_person_id"], FARAH)
        self.assertIn("close the incident", entry["review_step"])

    def test_a_reliability_defect_is_listed_with_its_recorder(self):
        window = reliability.open_window(self.store, self.admin, project_id=self.pid)
        defect = reliability.record_defect(
            self.store, self.admin, window["window_id"], severity="NON_SAFETY",
            summary="A stale lock on the receipt journal (fictional)",
            reference="RD-1 (fictional)")
        register = self.item("unresolved_issues_register")
        entry = [item for item in register["detail"]["entries"]
                 if item["ref"] == defect["id"]][0]
        self.assertEqual(entry["kind"], "reliability_defect")
        self.assertEqual(entry["owner_person_id"], FARAH)
        self.assertEqual(entry["detail"], "RD-1 (fictional)")

    def test_an_empty_register_is_reported_as_nothing_checked_and_does_not_block(self):
        created = dr.create_from_template(
            self.store, self.admin,
            template=dr.structure_template(self.store, self.admin, self.pid),
            name="Second site (fictional)", programme="IN-MH-TTC-DEMO-2")
        other = created["project"]["id"]
        record = so.record_shadow_observation(self.store, self.admin,
                                              project_id=other)
        register = record["by_item"]["unresolved_issues_register"]
        self.assertEqual(register["verdict"], "NOTHING_TO_CHECK")
        self.assertEqual(register["checked"], 0)
        self.assertEqual(record["nothing_checked"], ["unresolved_issues_register"])
        self.assertTrue(record["complete"])
        evidence = so.g4_evidence(self.store, self.admin, other)
        self.assertEqual(evidence["nothing_checked"],
                         ["unresolved_issues_register"])
        self.assertEqual(evidence["open_issues"], 0)


class TestTheRecordAndItsGate(ShadowObservationFixture):
    def test_the_record_versions_and_supersedes_the_one_before_it(self):
        first = self.observe()
        second = self.observe()
        self.assertEqual(second["version"], first["version"] + 1)
        self.assertEqual(second["supersedes"], first["record_id"])
        again = so.shadow_observation_history(self.store, self.records, self.pid)
        self.assertEqual([row["record_id"] for row in again],
                         [second["record_id"], first["record_id"]])
        self.assertEqual(again[1]["superseded_by"], second["record_id"])
        self.assertTrue(again[0]["current"])

    def test_a_gate_cannot_cite_the_item_names_alone(self):
        with self.assertRaises(ApiError) as caught:
            dr.record_gate_evidence(
                self.store, self.admin, release_ref="REL-G4", gate="G4",
                items=list(dr.GATES["G4"]["items"]),
                evidence_ref="G4 evidence (fictional)", signer_role="org_admin",
                project_id=self.pid)
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_UNRESOLVED")
        self.assertEqual(caught.exception.extra["required_items"],
                         list(dr.GATES["G4"]["items"]))

    def test_a_failing_arrangement_refuses_the_signature_and_names_the_owners(self):
        self.age_attestation()
        record = self.observe()
        with self.assertRaises(ApiError) as caught:
            self.sign(record_id=record["record_id"])
        error = caught.exception
        self.assertEqual(error.code, "G4_EVIDENCE_INCOMPLETE")
        self.assertEqual(error.extra["failing_items"], ["contact_drill"])
        self.assertEqual(error.extra["owners"],
                         ["org_admin", "utility_decision_officer"])
        self.assertEqual(error.extra["record_id"], record["record_id"])

    def test_only_the_current_record_can_be_cited(self):
        first = self.observe()
        second = self.observe()
        with self.assertRaises(ApiError) as caught:
            self.sign(record_id=first["record_id"])
        self.assertEqual(caught.exception.code, "GATE_EVIDENCE_STALE")
        self.assertEqual(caught.exception.extra["current_record_id"],
                         second["record_id"])

    def test_both_duty_owners_sign_the_record_they_were_shown(self):
        record = self.observe()
        first = self.sign(record_id=record["record_id"], role="org_admin")
        second = self.sign(who=self.officer, role="utility_decision_officer",
                           record_id=record["record_id"])
        self.assertEqual([first["signer_role"], second["signer_role"]],
                         ["org_admin", "utility_decision_officer"])
        for signed in (first, second):
            self.assertEqual({entry["ref"] for entry in signed["evidence_items"]},
                             {record["record_id"]})

    def test_one_person_is_not_two_signatures(self):
        self.sign(who=self.officer, role="utility_decision_officer")
        with self.assertRaises(ApiError) as caught:
            self.sign(who=self.officer, role="org_admin")
        self.assertEqual(caught.exception.code, "SAME_PERSON_CANNOT_HOLD_TWO_ROLES")

    def test_recording_is_a_measurement_not_a_permission(self):
        record = self.observe()
        self.assertIn("not a consent", record["never_grants_permission"])
        for who in (self.records, self.preparer):
            with self.subTest(person=who.person_id):
                with self.assertRaises(ApiError) as caught:
                    so.record_shadow_observation(self.store, who,
                                                 project_id=self.pid)
                self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")
        self.assertTrue(so.current_shadow_observation(
            self.store, self.records, self.pid))

    def test_the_record_leaves_an_event_in_the_audit_trail(self):
        record = self.observe()
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events WHERE entity_id=?",
            (record["record_id"],))]
        self.assertIn("SHADOW_OBSERVATION_RECORDED", actions)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
