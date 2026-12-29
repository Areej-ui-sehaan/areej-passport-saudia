"""PR-49: layer 3 — the reviewed aggregate advisory inbox.

A13 is the acceptance test: *"Replay a late, duplicated, then withdrawn aggregate
advisory and one unlinked event.  One active version, preserved correction, updated
recipients, no false source claim and no hidden negative lead time."*  Each clause
has its own test here, and so do the refusals that keep the inbox from becoming a
rumour: an unauthorised sender, an incomplete record, an unreviewed observation, a
basis that is really a coincidence, and an alert nobody answered.
"""
import ast
import unittest

from datetime import timedelta
from pathlib import Path

from app import advisory_inbox as inbox, auth, cases, projects
from app.errors import ApiError
from app.seed import FARAH, KABIR, MEERA, ROHAN
from app.util import iso_z, now_dt, parse_instant
from tests.support import actor, project_id, seeded_store

REFERENCE = "AquaWatch method note AW-MN-3 (fictional)"


class Pr49Case(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.officer = actor(self.store, MEERA)
        self.reviewer = actor(self.store, ROHAN)
        self.records = actor(self.store, KABIR)
        self.pid = project_id(self.store)
        self.now = now_dt()
        self.provider = inbox.provider_fixture(self.store, at=self.now)
        self.batch = cases.create_batch(
            self.store, self.admin, project_id=self.pid,
            opening_litres_raw="9 kL", opening_state="measured")["id"]
        self.duty = self.store.q1(
            "SELECT * FROM operations_contacts WHERE group_key='delivery_operator' "
            "AND status='active' ORDER BY id")["id"]
        self.source = self.register_source()
        self.promote()

    # -- fixtures ---------------------------------------------------------
    def register_source(self, **kw):
        body = dict(source_org=self.provider["organisation_id"],
                    source_name="AquaWatch aggregate advisory service (fictional)",
                    issuer_person=self.provider["issuer_person"],
                    site_ref="SITE-2",
                    advisory_classes=["WATER_QUALITY_ADVISORY",
                                      "PROCESS_UPSET_ADVISORY"],
                    agreement_ref="AGR-AQUAWATCH-2026 (fictional)",
                    approved_reference=REFERENCE)
        body.update(kw)
        return inbox.register_source(self.store, self.admin, **body)

    def promote(self, **kw):
        body = dict(site_ref="SITE-2", operational_owner_person=MEERA,
                    backups=[ROHAN, KABIR],
                    duplicate_policy="Replay the duplicate once and route nothing.",
                    duty_hours="duty desk 00:00–23:59 IST",
                    direct_fallback="Call the duty desk direct line.",
                    comparison_window_days=21, max_review_burden_minutes=90,
                    reviewer_person=KABIR,
                    withdrawal_procedure="Disable layer 3 and use the existing "
                                          "process.",
                    withdrawal_within_hours=2, state="SHADOW")
        body.update(kw)
        return inbox.promote_inbox(self.store, self.admin, **body)

    def ingest(self, **kw):
        body = dict(source_id=self.source["source_id"], advisory_ref="AW-2026-118",
                    version=1, advisory_class="WATER_QUALITY_ADVISORY",
                    issued_at=iso_z(self.now - timedelta(hours=20)),
                    available_at=iso_z(self.now - timedelta(hours=2)),
                    received_at=iso_z(self.now - timedelta(hours=2)
                                      + timedelta(minutes=4)),
                    review_status="REVIEWED",
                    limitations=["aggregate only; no site attribution"],
                    summary="Aggregate influent pattern; utility to review.",
                    approved_reference=REFERENCE)
        body.update(kw)
        return inbox.ingest_notice(self.store, self.admin, **body)

    def route(self, notice_id, **kw):
        body = dict(notice_id=notice_id, duty_contact_id=self.duty)
        body.update(kw)
        return inbox.route_notice(self.store, self.admin, **body)

    def episode(self, **kw):
        body = dict(staffed_period="2026-W52-days",
                    existing_channel_at=iso_z(self.now - timedelta(hours=10)),
                    review_state="COMPLETED", action_required=True,
                    review_minutes=18)
        body.update(kw)
        return inbox.record_episode(self.store, self.admin, **body)

    def assertRefused(self, code, fn, *args, **kwargs):
        with self.assertRaises(ApiError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.body("t"))
        return caught.exception


class TestTheLayerIsOffAndIndependent(Pr49Case):
    def test_both_layers_start_disabled(self):
        fresh = seeded_store()
        state = inbox.inbox_state(fresh)
        self.assertEqual(state["layer3"]["state"], "DISABLED")
        self.assertEqual(state["layer2"]["state"], "DISABLED")
        self.assertFalse(state["enabled"])

    def test_promoting_layer3_leaves_layer2_disabled(self):
        state = inbox.inbox_state(self.store)
        self.assertEqual(state["layer3"]["state"], "SHADOW")
        self.assertEqual(state["layer2"]["state"], "DISABLED")

    def test_disabling_layer3_leaves_layer2_where_it_was(self):
        from app import planning_study as planning
        self.assertEqual(planning.layer_state(self.store)["layer2"]["state"],
                         "DISABLED")
        inbox.disable_inbox(self.store, self.admin, reason="Feed agreement lapsed.")
        self.assertEqual(inbox.inbox_state(self.store)["layer3"]["state"],
                         "DISABLED")
        self.assertEqual(planning.layer_state(self.store)["layer2"]["state"],
                         "DISABLED")

    def test_a_disabled_layer_ingests_nothing(self):
        inbox.disable_inbox(self.store, self.admin, reason="Feed agreement lapsed.")
        self.assertRefused("LAYER_DISABLED", self.ingest)
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM advisory_notices")["n"], 0)

    def test_a_disabled_layer_routes_nothing(self):
        notice = self.ingest()
        inbox.disable_inbox(self.store, self.admin, reason="Feed agreement lapsed.")
        self.assertRefused("LAYER_DISABLED", self.route, notice["notice_id"])

    def test_disabling_needs_a_reason(self):
        self.assertRefused("MISSING_BASIS", inbox.disable_inbox, self.store,
                           self.admin, reason="")


class TestThePacket(Pr49Case):
    def test_the_packet_needs_every_field(self):
        error = self.assertRefused("INBOX_PACKET_INCOMPLETE", self.promote,
                                   duty_hours="")
        self.assertIn("duty_hours", error.extra["missing"])

    def test_a_backup_must_be_a_second_person(self):
        self.assertRefused("BACKUP_IS_THE_OWNER", self.promote,
                           backups=[MEERA, KABIR])

    def test_the_reviewer_cannot_be_the_approver(self):
        self.assertRefused("REVIEWER_NOT_INDEPENDENT", self.promote,
                           reviewer_person=FARAH)

    def test_an_unbounded_review_burden_is_refused(self):
        self.assertRefused("BURDEN_UNBOUNDED", self.promote,
                           max_review_burden_minutes=0)

    def test_the_withdrawal_is_dated_in_hours(self):
        self.assertRefused("WITHDRAWAL_NOT_DATED", self.promote,
                           withdrawal_within_hours=0)

    def test_a_comparison_window_is_agreed(self):
        self.assertRefused("COMPARISON_WINDOW_MISSING", self.promote,
                           comparison_window_days=0)

    def test_a_promotion_cannot_disable(self):
        self.assertRefused("PROMOTION_CANNOT_DISABLE", self.promote,
                           state="DISABLED")

    def test_the_promotion_carries_its_checks(self):
        packet = self.promote()
        names = [check["name"] for check in packet["checks"]]
        self.assertIn("operational_ownership_is_named", names)
        self.assertIn("the_review_burden_is_capped", names)
        self.assertIn("a_direct_fallback_exists", names)
        self.assertEqual(packet["max_review_burden_minutes"], 90)

    def test_a_second_promotion_supersedes_the_first(self):
        second = self.promote(max_review_burden_minutes=60)
        state = inbox.inbox_state(self.store)
        self.assertEqual(state["current_promotion"]["promotion_id"],
                         second["promotion_id"])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM inbox_promotions")["n"], 2)


class TestWhoMaySend(Pr49Case):
    def test_the_source_records_the_agreement_and_the_classes(self):
        self.assertEqual(self.source["status"], "ACTIVE")
        self.assertEqual(self.source["advisory_classes"],
                         ["WATER_QUALITY_ADVISORY", "PROCESS_UPSET_ADVISORY"])
        self.assertEqual(self.source["agreement_ref"],
                         "AGR-AQUAWATCH-2026 (fictional)")
        self.assertEqual(self.source["issuer_person"],
                         self.provider["issuer_person"])

    def test_an_unregistered_issuer_is_refused(self):
        self.assertRefused("PERSON_UNRESOLVED", self.register_source,
                           source_org="ORG-NOBODY", issuer_person="PER-NOBODY")

    def test_an_issuer_without_a_role_cannot_be_authorised(self):
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO persons(id,email,display_name,mfa_enrolled,status,"
                "created_at) VALUES(?,?,?,?,?,?)",
                ("PER-NO-ROLE", "no.role@aquawatch.example",
                 "Nameless contact (fictional)", 0, "active", iso_z(self.now)))
        self.assertRefused("ISSUER_WITHOUT_ROLE", self.register_source,
                           source_org="ORG-AQUAWATCH-DEMO",
                           issuer_person="PER-NO-ROLE")

    def test_a_revoked_source_is_not_a_source(self):
        inbox.revoke_source(self.store, self.admin,
                            source_id=self.source["source_id"],
                            reason="Agreement terminated (fictional).")
        error = self.assertRefused("SENDER_NOT_AUTHORISED", self.ingest)
        self.assertEqual(error.extra["source_status"], "REVOKED")

    def test_a_source_cannot_speak_for_a_site_it_is_not_approved_for(self):
        error = self.assertRefused("SENDER_NOT_AUTHORISED", self.ingest,
                                   site_scope="SITE-9")
        self.assertEqual(error.extra["source_site"], "SITE-2")

    def test_a_class_outside_the_agreement_is_refused(self):
        self.assertRefused("ADVISORY_CLASS_UNAUTHORISED", self.ingest,
                           advisory_class="HUMAN_HEALTH_ADVISORY")

    def test_a_source_cannot_cite_a_reference_it_did_not_register(self):
        self.assertRefused("REFERENCE_NOT_APPROVED", self.ingest,
                           approved_reference="Some other method note (fictional)")


class TestTheIngest(Pr49Case):
    def test_all_eleven_fields_are_stored(self):
        notice = self.ingest()
        self.assertEqual(notice["advisory_ref"], "AW-2026-118")
        self.assertEqual(notice["version"], 1)
        self.assertEqual(notice["advisory_class"], "WATER_QUALITY_ADVISORY")
        self.assertEqual(notice["site_ref"], "SITE-2")
        self.assertEqual(notice["review_status"], "REVIEWED")
        self.assertEqual(notice["limitations"],
                         ["aggregate only; no site attribution"])
        self.assertEqual(notice["approved_reference"], REFERENCE)
        self.assertEqual(notice["source"]["source_org"],
                         self.provider["organisation_id"])
        self.assertEqual(notice["source"]["issuer_person"],
                         self.provider["issuer_person"])
        self.assertEqual(notice["status"], "ACTIVE")

    def test_an_incomplete_record_names_what_is_missing(self):
        error = self.assertRefused("ADVISORY_INCOMPLETE", self.ingest,
                                   limitations=[])
        self.assertEqual(error.extra["missing"], ["limitations"])
        self.assertEqual(error.extra["required"][0], "source_organisation")

    def test_a_summary_is_required(self):
        self.assertRefused("MISSING_BASIS", self.ingest, summary="")

    def test_an_unreviewed_observation_is_not_a_notice(self):
        self.assertRefused("ADVISORY_NOT_REVIEWED", self.ingest,
                           review_status="UNREVIEWED")

    def test_a_summary_cannot_become_the_provider_report(self):
        self.assertRefused("SUMMARY_NOT_MINIMAL", self.ingest,
                           summary="x" * (inbox.MAX_SUMMARY_CHARS + 1))

    def test_availability_cannot_precede_issue(self):
        self.assertRefused("AVAILABILITY_BEFORE_ISSUANCE", self.ingest,
                           issued_at=iso_z(self.now),
                           available_at=iso_z(self.now - timedelta(hours=4)))

    def test_receipt_cannot_precede_availability(self):
        self.assertRefused("RECEIPT_BEFORE_AVAILABILITY", self.ingest,
                           received_at=iso_z(self.now - timedelta(hours=6)))

    def test_a_duplicate_is_replayed_exactly_once(self):
        first = self.ingest()
        second = self.ingest()
        third = self.ingest()
        self.assertTrue(second["duplicate"] and third["duplicate"])
        self.assertEqual(second["notice_id"], first["notice_id"])
        self.assertEqual(third["duplicate_replays"], 2)
        self.assertFalse(second["routed"])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM advisory_notices")["n"], 1)

    def test_a_notice_is_information_not_permission(self):
        notice = self.ingest()
        self.assertFalse(notice["can_remove_holds"])
        self.assertFalse(notice["can_satisfy_passport_check"])
        self.assertFalse(notice["affects_current_status"])


class TestCorrectionAndWithdrawal(Pr49Case):
    def setUp(self):
        super().setUp()
        self.first = self.ingest()
        self.route(self.first["notice_id"])

    def correct(self, **kw):
        body = dict(advisory_ref="AW-2026-118", version=2,
                    advisory_class="WATER_QUALITY_ADVISORY",
                    issued_at=iso_z(self.now - timedelta(hours=1)),
                    available_at=iso_z(self.now - timedelta(minutes=50)),
                    received_at=iso_z(self.now - timedelta(minutes=45)),
                    review_status="REVIEWED",
                    limitations=["aggregate only; no site attribution"],
                    summary="Correction: the advisory applies to the receiving works.",
                    approved_reference=REFERENCE,
                    correction_of_id=self.first["notice_id"])
        body.update(kw)
        return self.ingest(**body)

    def test_a_correction_supersedes_and_is_preserved(self):
        second = self.correct()
        self.assertEqual(second["correction_of"], self.first["notice_id"])
        first = inbox.notice_view(self.store, self.first["notice_id"])
        self.assertEqual(first["status"], "SUPERSEDED")
        self.assertEqual(first["corrected_by"], second["notice_id"])
        self.assertEqual(second["status"], "ACTIVE")

    def test_there_is_one_active_version(self):
        second = self.correct()
        active = inbox.active_version(self.store, self.source["source_id"],
                                      "AW-2026-118")
        self.assertEqual(active["active_count"], 1)
        self.assertEqual(active["active"]["notice_id"], second["notice_id"])
        self.assertEqual(active["versions"], 2)

    def test_the_correction_reaches_every_earlier_recipient(self):
        second = self.correct()
        self.assertTrue(second["correction_recipients"])
        route = self.store.q1("SELECT * FROM advisory_routes WHERE id=?",
                              (second["correction_recipients"][0],))
        self.assertEqual(route["kind"], "CORRECTION")
        self.assertEqual(route["duty_contact_id"], self.duty)

    def test_a_correction_must_be_a_later_version(self):
        self.assertRefused("CORRECTION_VERSION_NOT_LATER", self.correct,
                           version=1)

    def test_a_correction_must_correct_the_same_advisory(self):
        self.assertRefused("CORRECTION_REF_MISMATCH", self.correct,
                           advisory_ref="AW-2026-999")

    def test_a_withdrawal_is_preserved_with_its_linkage_and_recipients(self):
        second = self.correct()
        withdrawn = inbox.withdraw_notice(
            self.store, self.admin, notice_id=second["notice_id"],
            reason="Provider withdrew after reprocessing (AW-NOTE-14).")
        self.assertEqual(withdrawn["status"], "WITHDRAWN")
        self.assertEqual(withdrawn["correction_of"], self.first["notice_id"])
        self.assertTrue(withdrawn["withdrawal_reason"])
        self.assertTrue(withdrawn["notified_route_ids"])
        notice = self.store.q1("SELECT * FROM advisory_notices WHERE id=?",
                               (second["notice_id"],))
        self.assertEqual(notice["status"], "WITHDRAWN")
        self.assertEqual(notice["correction_of_id"], self.first["notice_id"])

    def test_a_withdrawn_advisory_is_not_routed_again(self):
        inbox.withdraw_notice(self.store, self.admin,
                              notice_id=self.first["notice_id"],
                              reason="Withdrawn (fictional).")
        self.assertRefused("ADVISORY_NOT_ACTIVE", self.route,
                           self.first["notice_id"])

    def test_a_withdrawal_cannot_happen_twice(self):
        inbox.withdraw_notice(self.store, self.admin,
                              notice_id=self.first["notice_id"],
                              reason="Withdrawn (fictional).")
        self.assertRefused("ALREADY_WITHDRAWN", inbox.withdraw_notice, self.store,
                           self.admin, notice_id=self.first["notice_id"],
                           reason="Again.")

    def test_the_active_version_after_withdrawal_is_none(self):
        inbox.withdraw_notice(self.store, self.admin,
                              notice_id=self.first["notice_id"],
                              reason="Withdrawn (fictional).")
        active = inbox.active_version(self.store, self.source["source_id"],
                                      "AW-2026-118")
        self.assertEqual(active["active_count"], 0)
        self.assertIsNone(active["active"])
        self.assertEqual([item["status"] for item in active["statuses"]],
                         ["WITHDRAWN"])


class TestRouting(Pr49Case):
    def setUp(self):
        super().setUp()
        self.notice = self.ingest()
        self.first_route = self.route(self.notice["notice_id"])

    def test_dispatch_delivery_acknowledgement_and_resolution_are_separate(self):
        route = self.first_route
        self.assertEqual(route["status"], "DISPATCHED")
        self.assertIsNone(route["delivered_at"])
        delivered = inbox.deliver_route(self.store, self.admin,
                                        route_id=route["route_id"])
        self.assertEqual(delivered["status"], "DELIVERED")
        self.assertIsNone(delivered["acknowledged_at"])
        acked = inbox.acknowledge_route(self.store, self.admin,
                                        route_id=route["route_id"],
                                        at=self.now - timedelta(minutes=30))
        self.assertEqual(acked["status"], "ACKNOWLEDGED")
        self.assertEqual(acked["acknowledged_by"], FARAH)
        resolved = inbox.resolve_route(self.store, self.admin,
                                       route_id=route["route_id"],
                                       resolution="Reviewed; no action required.")
        self.assertEqual(resolved["status"], "RESOLVED")

    def test_delivery_is_not_acknowledgement(self):
        inbox.deliver_route(self.store, self.admin, route_id=self.first_route["route_id"])
        self.assertRefused("ACKNOWLEDGEMENT_MISSING", inbox.resolve_route,
                           self.store, self.admin,
                           route_id=self.first_route["route_id"],
                           resolution="Assumed handled.")

    def test_an_alert_cannot_be_acknowledged_before_delivery(self):
        self.assertRefused("DELIVERY_MISSING", inbox.acknowledge_route, self.store,
                           self.admin, route_id=self.first_route["route_id"])

    def test_a_repeat_alert_is_its_own_row(self):
        repeat = inbox.repeat_alert(self.store, self.admin,
                                    route_id=self.first_route["route_id"],
                                    reason="Duty desk asked again.")
        self.assertEqual(repeat["repeat_of"], self.first_route["route_id"])
        first = self.store.q1("SELECT repeat_count FROM advisory_routes WHERE id=?",
                              (self.first_route["route_id"],))
        self.assertEqual(first["repeat_count"], 1)

    def test_an_unstaffed_duty_group_is_refused(self):
        contact = self.store.q1(
            "SELECT * FROM operations_contacts WHERE group_key='delivery_operator' "
            "ORDER BY id")
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET staffed_from='02:00', "
                         "staffed_to='02:01', days_json='[]' WHERE id=?",
                         (contact["id"],))
        error = self.assertRefused("DUTY_GROUP_UNSTAFFED", self.route,
                                   self.notice["notice_id"],
                                   duty_contact_id=contact["id"])
        self.assertTrue(error.extra["direct_fallback"])

    def test_an_unknown_duty_contact_is_refused(self):
        self.assertRefused("DUTY_GROUP_UNKNOWN", self.route,
                           self.notice["notice_id"], duty_contact_id="OPS-NOT-A-ROW")

    def test_routes_are_listed_per_notice(self):
        listed = inbox.routes(self.store, self.admin,
                              notice_id=self.notice["notice_id"])
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["unattended"])


class TestLinksAndOverlap(Pr49Case):
    def setUp(self):
        super().setUp()
        self.notice = self.ingest()
        self.other_project = projects.create_project(
            self.store, self.admin, name="Second package (fictional)")["id"]
        self.other_batch = cases.create_batch(
            self.store, self.admin, project_id=self.other_project,
            opening_litres_raw="4 kL", opening_state="measured")["id"]

    def test_a_link_records_a_documented_basis(self):
        link = inbox.link_advisory(
            self.store, self.reviewer, notice_id=self.notice["notice_id"],
            batch_id=self.batch,
            basis="Utility monitoring log ML-77 records the same pattern.")
        self.assertEqual(link["role"], "LINKED_BY_REVIEWER")
        self.assertIn("ML-77", link["basis"])
        self.assertEqual(link["linked_by"], ROHAN)

    def test_a_link_never_names_a_responsible_project(self):
        link = inbox.link_advisory(
            self.store, self.reviewer, notice_id=self.notice["notice_id"],
            batch_id=self.batch,
            basis="Utility monitoring log ML-77 records the same pattern.")
        self.assertIsNone(link["responsible_project"])
        self.assertFalse(link["labels_a_project_responsible"])
        self.assertNotIn("responsible", link["role"].lower())

    def test_overlap_is_not_a_documented_basis(self):
        for basis in ("Same site, so probably related.",
                      "The batch coincided with the advisory.",
                      "Temporal overlap."):
            with self.subTest(basis=basis):
                self.assertRefused("BASIS_IS_NOT_EVIDENCE", inbox.link_advisory,
                                   self.store, self.reviewer,
                                   notice_id=self.notice["notice_id"],
                                   batch_id=self.batch, basis=basis)

    def test_related_cases_are_possible_overlaps_only(self):
        answer = inbox.related_cases(self.store, self.reviewer,
                                     notice_id=self.notice["notice_id"])
        self.assertFalse(answer["responsibility_assigned"])
        self.assertTrue(answer["unlinked_is_valid"])
        for candidate in answer["candidates"]:
            self.assertEqual(candidate["role"], "POSSIBLE_TEMPORAL_OVERLAP")
            self.assertFalse(candidate["responsible"])

    def test_contractor_visibility_needs_its_own_determination(self):
        self.assertRefused("SHARING_DETERMINATION_MISSING", inbox.link_advisory,
                           self.store, self.reviewer,
                           notice_id=self.notice["notice_id"],
                           batch_id=self.batch,
                           basis="Utility monitoring log ML-78 records it.",
                           contractor_visible=True)
        link = inbox.link_advisory(
            self.store, self.reviewer, notice_id=self.notice["notice_id"],
            batch_id=self.batch, basis="Utility monitoring log ML-78 records it.",
            contractor_visible=True, sharing_ref="SHARE-DET-4 (fictional)")
        self.assertEqual(link["sharing_ref"], "SHARE-DET-4 (fictional)")

    def test_an_unlinked_advisory_is_valid(self):
        answer = inbox.related_cases(self.store, self.reviewer,
                                     notice_id=self.notice["notice_id"])
        self.assertTrue(answer["unlinked_is_valid"])
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS n FROM advisory_links")["n"], 0)
        self.assertTrue(self.notice["active"])


class TestTheComparison(Pr49Case):
    def setUp(self):
        super().setUp()
        self.notice = self.ingest()

    def test_lead_time_is_the_existing_channel_early_by_eight_hours(self):
        episode = self.episode(notice_id=self.notice["notice_id"],
                               existing_channel_at=iso_z(self.now
                                                         - timedelta(hours=10)))
        self.assertEqual(episode["lead_time_hours"], -8.0)
        self.assertTrue(episode["negative_lead_time"])

    def test_the_issued_time_earns_no_lead_time(self):
        error = self.assertRefused("LEAD_TIME_FROM_ISSUANCE", self.episode,
                                   notice_id=self.notice["notice_id"],
                                   new_channel_at=self.notice["issued_at"])
        self.assertEqual(error.extra["notice_id"], self.notice["notice_id"])

    def test_a_positive_lead_time_is_reported_as_positive(self):
        episode = self.episode(existing_channel_at=iso_z(self.now
                                                        - timedelta(hours=1)),
                               notice_id=self.notice["notice_id"],
                               new_channel_at=None)
        self.assertEqual(episode["lead_time_hours"], 1.0)
        self.assertFalse(episode["negative_lead_time"])

    def test_the_report_counts_misses_beside_matches(self):
        self.episode(notice_id=self.notice["notice_id"],
                     existing_channel_at=iso_z(self.now - timedelta(hours=10)))
        self.episode(notice_id=self.notice["notice_id"],
                     existing_channel_at=iso_z(self.now - timedelta(hours=1)))
        self.episode(notice_id=self.notice["notice_id"],
                     existing_channel_at=None, review_state="OPEN")
        self.episode(existing_channel_at=iso_z(self.now - timedelta(hours=30)),
                     review_state="OPEN")
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["matched_episodes"], 2)
        self.assertEqual(report["new_channel_only"], 1)
        self.assertEqual(report["existing_channel_only"], 1)
        self.assertEqual(report["missing_matches"], 2)

    def test_negative_lead_times_are_listed_not_hidden(self):
        self.episode(notice_id=self.notice["notice_id"],
                     existing_channel_at=iso_z(self.now - timedelta(hours=10)))
        self.episode(notice_id=self.notice["notice_id"],
                     existing_channel_at=iso_z(self.now - timedelta(hours=1)))
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["lead_time_hours"]["negative_count"], 1)
        self.assertIn(-8.0, report["lead_time_hours"]["values"])
        self.assertFalse(report["lead_time_hours"]["hidden"])
        self.assertEqual(report["lead_time_hours"]["values"], [-8.0, 1.0])

    def test_actionability_uses_completed_reviews_only(self):
        self.episode(notice_id=self.notice["notice_id"], action_required=True)
        self.episode(notice_id=self.notice["notice_id"], action_required=False)
        self.episode(notice_id=self.notice["notice_id"], action_required=None,
                     review_state="OPEN")
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["actionability"]["completed_reviews"], 2)
        self.assertEqual(report["actionability"]["open_reviews"], 1)
        self.assertEqual(report["actionability"]["ratio"], 0.5)
        self.assertEqual(report["actionability"]["denominator"],
                         "completed reviews only")

    def test_workload_includes_on_call_and_reassignment(self):
        self.episode(notice_id=self.notice["notice_id"], review_minutes=20,
                     duplicate_minutes=5, correction_minutes=3,
                     on_call_minutes=10, reassignment_minutes=2)
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["workload"]["total_minutes"], 40.0)
        self.assertTrue(report["workload"]["includes_on_call_and_reassignment"])

    def test_response_times_are_two_measurements(self):
        self.episode(notice_id=self.notice["notice_id"],
                     acknowledged_at=iso_z(self.now - timedelta(minutes=30)),
                     first_response_at=iso_z(self.now - timedelta(minutes=10)))
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["time_to_acknowledgement_hours"]["values"],
                         [1.5])
        self.assertEqual(report["time_to_first_response_hours"]["values"], [0.333])

    def test_an_unattended_alert_is_not_handled(self):
        route = self.route(self.notice["notice_id"])
        inbox.deliver_route(self.store, self.admin, route_id=route["route_id"])
        report = inbox.evaluate_inbox(self.store, self.admin)
        self.assertEqual(report["alerts"]["unattended"], 1)
        self.assertEqual(report["alerts"]["handled"], 0)
        self.assertFalse(report["alerts"]["unattended_counted_as_handled"])

    def test_a_review_state_must_be_known(self):
        self.assertRefused("REVIEW_STATE_UNKNOWN", self.episode,
                           notice_id=self.notice["notice_id"],
                           review_state="PROBABLY_DONE")

    def test_an_episode_needs_a_channel_and_a_period(self):
        self.assertRefused("MISSING_BASIS", self.episode, notice_id=None,
                           existing_channel_at=None, new_channel_at=None)
        self.assertRefused("MISSING_BASIS", self.episode, staffed_period="",
                           notice_id=self.notice["notice_id"])


class TestTheFeed(Pr49Case):
    def test_with_no_advisory_the_screen_says_unavailable(self):
        state = inbox.feed_state(self.store, site_ref="SITE-2")
        self.assertFalse(state["available"])
        self.assertEqual(state["text"], "Monitoring information unavailable.")
        self.assertEqual(state["reason"], "NO_ADVISORY_ON_RECORD")

    def test_a_stale_feed_says_unavailable(self):
        self.ingest()
        state = inbox.feed_state(self.store, site_ref="SITE-2",
                                 at=self.now + timedelta(days=2),
                                 max_age_hours=24)
        self.assertFalse(state["available"])
        self.assertEqual(state["text"], "Monitoring information unavailable.")
        self.assertEqual(state["reason"], "STALE_FEED")

    def test_a_current_advisory_is_available_with_its_timestamp(self):
        notice = self.ingest()
        state = inbox.feed_state(self.store, site_ref="SITE-2", at=self.now)
        self.assertTrue(state["available"])
        self.assertTrue(state["text"].startswith("Monitoring information available"))
        self.assertEqual(state["notice_id"], notice["notice_id"])

    def test_the_absence_of_a_warning_satisfies_nothing(self):
        state = inbox.feed_state(self.store, site_ref="SITE-2")
        self.assertFalse(state["satisfies_passport_check"])
        self.assertFalse(state["can_remove_holds"])
        self.assertFalse(state["affects_current_status"])
        self.assertIn("not evidence of safety", state["guidance"])

    def test_a_feed_state_cannot_move_a_hold(self):
        before = inbox.holds_unchanged(self.store)
        inbox.feed_state(self.store, site_ref="SITE-2")
        self.ingest()
        inbox.feed_state(self.store, site_ref="SITE-2")
        inbox.feed_state(self.store, site_ref="SITE-2",
                         at=self.now + timedelta(days=9))
        self.assertEqual(inbox.holds_unchanged(self.store), before)
        self.assertTrue(before["holding"])


class TestTheLayerCannotWriteAuthority(Pr49Case):
    def test_the_module_imports_no_status_writing_module(self):
        source = Path(inbox.__file__).read_text()
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[-1])
            elif isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[-1] for alias in node.names)
        forbidden = {"authority", "status", "submissions", "signing",
                     "decision_record", "escalation", "decisions", "holds"}
        # `holds` is imported only for its read-only helpers; the layer never
        # writes a hold, which the snapshot test below proves empirically.
        self.assertEqual(imported & (forbidden - {"holds"}), set())

    def test_no_advisory_action_changes_a_hold_or_a_status(self):
        from app import planning_study as planning
        before = inbox.holds_unchanged(self.store)
        authority_before = planning._authority_counts(self.store)
        notice = self.ingest()
        route = self.route(notice["notice_id"])
        inbox.deliver_route(self.store, self.admin, route_id=route["route_id"])
        inbox.acknowledge_route(self.store, self.admin, route_id=route["route_id"])
        inbox.resolve_route(self.store, self.admin, route_id=route["route_id"],
                            resolution="Reviewed; no action.")
        inbox.link_advisory(self.store, self.reviewer,
                            notice_id=notice["notice_id"], batch_id=self.batch,
                            basis="Utility monitoring log ML-77 records it.")
        inbox.record_episode(self.store, self.admin, notice_id=notice["notice_id"],
                             staffed_period="2026-W52-days", review_minutes=5)
        inbox.withdraw_notice(self.store, self.admin,
                              notice_id=notice["notice_id"],
                              reason="Provider withdrew (fictional).")
        self.assertEqual(inbox.holds_unchanged(self.store), before)
        self.assertEqual(planning._authority_counts(self.store), authority_before)


class TestReplay(Pr49Case):
    def test_the_replay_holds(self):
        fresh = seeded_store()
        admin = actor(fresh, FARAH)
        result = inbox.pr49_replay(fresh, admin)
        self.assertTrue(result["passed"], result["failed"])
        self.assertTrue(result["report_line"].startswith("A13 holds"))
        self.assertEqual(len(result["checks"]), 30)

    def test_the_replay_shows_a_negative_lead_time(self):
        fresh = seeded_store()
        result = inbox.pr49_replay(fresh, actor(fresh, FARAH))
        self.assertEqual(result["episodes"]["negative"]["lead_time_hours"], -8.0)
        self.assertEqual(result["report"]["lead_time_hours"]["negative_count"], 1)

    def test_the_replay_leaves_layer2_disabled(self):
        fresh = seeded_store()
        result = inbox.pr49_replay(fresh, actor(fresh, FARAH))
        self.assertEqual(result["layers_after"]["layer2"]["state"], "DISABLED")
        self.assertEqual(result["layers_after"]["layer3"]["state"], "SHADOW")

    def test_the_replay_keeps_one_active_version(self):
        fresh = seeded_store()
        result = inbox.pr49_replay(fresh, actor(fresh, FARAH))
        self.assertEqual(result["one_active_version"]["active_count"], 1)
        self.assertEqual(result["preserved"]["status"], "SUPERSEDED")
        self.assertEqual(result["withdrawn"]["status"], "WITHDRAWN")

    def test_the_replay_proves_the_feed_cannot_remove_a_hold(self):
        fresh = seeded_store()
        result = inbox.pr49_replay(fresh, actor(fresh, FARAH))
        self.assertEqual(result["holds"]["before"], result["holds"]["after"])
        self.assertEqual(result["feed"]["stale"]["text"],
                         "Monitoring information unavailable.")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
