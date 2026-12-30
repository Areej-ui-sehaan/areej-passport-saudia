"""PR-49 HTTP contract: layer 3 — the reviewed aggregate advisory inbox.

The domain behaviour (A13's replay, the lead-time arithmetic, the refusals behind it)
is covered in `tests/test_pr49_advisory_inbox.py`; this file asserts the surface —
status codes, bodies and refusal codes over real tokens.
"""
import unittest

from datetime import timedelta

from app import cases, projects
from app.seed import ASHA, FARAH, KABIR, MEERA, ROHAN, UTIL_ORG
from app.util import iso_z, now_dt
from tests.support import actor, project_id
from tests.test_http_pr24 import Pr24HttpFixture

REFERENCE = "AquaWatch method note AW-MN-3 (fictional)"


class Pr49HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.now = now_dt()
        self.reviewer_tok = self.dev_token(ROHAN, UTIL_ORG)
        self.batch = cases.create_batch(
            self.store, actor(self.store, FARAH), project_id=self.pid,
            opening_litres_raw="9 kL", opening_state="measured")["id"]
        self.other_project = projects.create_project(
            self.store, actor(self.store, FARAH),
            name="Second package (fictional)")["id"]
        self.other_batch = cases.create_batch(
            self.store, actor(self.store, FARAH), project_id=self.other_project,
            opening_litres_raw="4 kL", opening_state="measured")["id"]
        self.duty = self.store.q1(
            "SELECT * FROM operations_contacts WHERE group_key='delivery_operator' "
            "AND status='active' ORDER BY id")["id"]
        self.issuer = "PER-AQUAWATCH-ISSUER"
        with self.store.tx() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO organisations(id,legal_name,display_name,"
                "org_type,status,verified_by,verified_at,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                ("ORG-AQUAWATCH-DEMO", "AquaWatch Monitoring Services Private "
                 "Limited (fictional)", "AquaWatch (fictional)",
                 "monitoring_provider", "verified", FARAH, iso_z(self.now),
                 iso_z(self.now)))
            conn.execute(
                "INSERT OR IGNORE INTO persons(id,email,display_name,mfa_enrolled,"
                "status,created_at) VALUES(?,?,?,?,?,?)",
                (self.issuer, "issuer@aquawatch.example",
                 "Ishaan, AquaWatch duty issuer (fictional)", 0, "active",
                 iso_z(self.now)))
            conn.execute(
                "INSERT OR IGNORE INTO memberships(id,person_id,organisation_id,"
                "role,status,created_at) VALUES(?,?,?,?,?,?)",
                ("MEM-AQUAWATCH-ISSUER", self.issuer, "ORG-AQUAWATCH-DEMO",
                 "org_admin", "active", iso_z(self.now)))

    # -- fixtures ---------------------------------------------------------
    def register_source(self, **kw):
        body = {"source_org": "ORG-AQUAWATCH-DEMO",
                "source_name": "AquaWatch aggregate advisory service (fictional)",
                "issuer_person": self.issuer, "site_ref": "SITE-2",
                "advisory_classes": ["WATER_QUALITY_ADVISORY"],
                "agreement_ref": "AGR-AQUAWATCH-2026 (fictional)",
                "approved_reference": REFERENCE}
        body.update(kw)
        return self.call("POST", "/v1/advisory-inbox/sources", body,
                         token=self.admin_tok)

    def promote(self, **kw):
        body = {"site_ref": "SITE-2", "operational_owner_person": MEERA,
                "backups": [ROHAN, KABIR],
                "duplicate_policy": "Replay the duplicate once; route nothing.",
                "duty_hours": "duty desk 00:00–23:59 IST",
                "direct_fallback": "Call the duty desk direct line.",
                "comparison_window_days": 21, "max_review_burden_minutes": 90,
                "reviewer_person": KABIR,
                "withdrawal_procedure": "Disable layer 3 and use the existing "
                                        "process.",
                "withdrawal_within_hours": 2, "state": "SHADOW"}
        body.update(kw)
        return self.call("POST", "/v1/advisory-inbox/promote", body,
                         token=self.admin_tok)

    def ingest(self, **kw):
        body = {"source_id": self.source_id, "advisory_ref": "AW-2026-118",
                "version": 1, "advisory_class": "WATER_QUALITY_ADVISORY",
                "issued_at": iso_z(self.now - timedelta(hours=20)),
                "available_at": iso_z(self.now - timedelta(hours=2)),
                "received_at": iso_z(self.now - timedelta(hours=2)
                                     + timedelta(minutes=4)),
                "review_status": "REVIEWED",
                "limitations": ["aggregate only; no site attribution"],
                "summary": "Aggregate influent pattern; utility to review.",
                "approved_reference": REFERENCE}
        body.update(kw)
        return self.call("POST", "/v1/advisories", body, token=self.admin_tok)

    def enabled(self):
        status, source = self.register_source()
        self.assertEqual(status, 201, source)
        self.source_id = source["source_id"]
        status, packet = self.promote()
        self.assertEqual(status, 201, packet)
        return packet

    def routed_notice(self):
        status, notice = self.ingest()
        self.assertEqual(status, 201, notice)
        status, route = self.call("POST",
                                  f"/v1/advisories/{notice['notice_id']}/route",
                                  {"duty_contact_id": self.duty},
                                  token=self.admin_tok)
        self.assertEqual(status, 201, route)
        return notice, route


class TestTheLayerSurface(Pr49HttpFixture):
    def test_health_marker_is_the_current_release(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-56")

    def test_both_layers_are_served_and_start_disabled(self):
        status, body = self.call("GET", "/v1/advisory-inbox/layers",
                                 token=self.officer_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["layer3"]["state"], "DISABLED")
        self.assertEqual(body["layer2"]["state"], "DISABLED")
        self.assertFalse(body["enabled"])
        self.assertIn("enabled independently", body["summary"])

    def test_an_ingest_on_a_disabled_layer_is_refused(self):
        status, source = self.register_source()
        self.assertEqual(status, 201, source)
        self.source_id = source["source_id"]
        status, body = self.ingest()
        self.assertEqual(status, 409, body)
        self.assertEqual(body["code"], "LAYER_DISABLED")
        self.assertEqual(body["layer"], "LAYER3")

    def test_a_promotion_needs_the_packet_over_http(self):
        status, source = self.register_source()
        self.assertEqual(status, 201, source)
        self.source_id = source["source_id"]
        status, body = self.promote(backups=[])
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "INBOX_PACKET_INCOMPLETE")
        self.assertEqual(body["missing"], ["backups"])

    def test_a_promoted_layer_serves_its_packet(self):
        packet = self.enabled()
        self.assertEqual(packet["state"], "SHADOW")
        self.assertEqual(packet["max_review_burden_minutes"], 90)
        self.assertEqual(packet["layers"]["layer2"]["state"], "DISABLED")
        status, state = self.call("GET", "/v1/advisory-inbox/layers",
                                  token=self.officer_tok)
        self.assertEqual(state["layer3"]["state"], "SHADOW")
        self.assertEqual(state["layer2"]["state"], "DISABLED")

    def test_a_promotion_cannot_be_signed_by_its_own_reviewer(self):
        status, source = self.register_source()
        self.source_id = source["source_id"]
        status, body = self.promote(reviewer_person=FARAH)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "REVIEWER_NOT_INDEPENDENT")

    def test_disabling_needs_a_reason_and_leaves_layer2_alone(self):
        self.enabled()
        status, body = self.call("POST", "/v1/advisory-inbox/disable", {},
                                 token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, state = self.call("POST", "/v1/advisory-inbox/disable",
                                  {"reason": "Feed agreement lapsed."},
                                  token=self.admin_tok)
        self.assertEqual(status, 200, state)
        self.assertEqual(state["layer3"]["state"], "DISABLED")
        self.assertEqual(state["layer2"]["state"], "DISABLED")


class TestTheIngestSurface(Pr49HttpFixture):
    def setUp(self):
        super().setUp()
        self.enabled()

    def test_a_source_is_registered_listed_and_revoked(self):
        status, listed = self.call("GET", "/v1/advisory-inbox/sources?site=SITE-2",
                                   token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(len(listed["sources"]), 1)
        self.assertEqual(listed["sources"][0]["approved_reference"], REFERENCE)
        status, revoked = self.call(
            "POST",
            f"/v1/advisory-inbox/sources/{self.source_id}/revoke",
            {"reason": "Agreement terminated (fictional)."},
            token=self.admin_tok)
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked["status"], "REVOKED")
        status, body = self.ingest()
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "SENDER_NOT_AUTHORISED")

    def test_an_incomplete_record_is_refused_over_http(self):
        status, body = self.ingest(limitations=[], summary="")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ADVISORY_INCOMPLETE")
        self.assertEqual(sorted(body["missing"]), ["limitations"])

    def test_an_unreviewed_observation_is_refused_over_http(self):
        status, body = self.ingest(review_status="UNREVIEWED")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ADVISORY_NOT_REVIEWED")

    def test_a_preparer_cannot_ingest_an_advisory(self):
        status, body = self.call("POST", "/v1/advisories",
                                 {"source_id": self.source_id}, token=self.preparer_tok)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "OUT_OF_SCOPE")

    def test_a_notice_is_served_with_its_three_false_flags(self):
        status, notice = self.ingest()
        self.assertEqual(status, 201, notice)
        self.assertEqual(notice["advisory_ref"], "AW-2026-118")
        self.assertFalse(notice["can_remove_holds"])
        self.assertFalse(notice["can_satisfy_passport_check"])
        self.assertFalse(notice["affects_current_status"])
        status, fetched = self.call("GET",
                                    f"/v1/advisories/{notice['notice_id']}",
                                    token=self.officer_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["source"]["source_org"], "ORG-AQUAWATCH-DEMO")

    def test_a_duplicate_is_served_once(self):
        first = self.ingest()[1]
        second = self.ingest()[1]
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["notice_id"], first["notice_id"])
        status, listed = self.call("GET", "/v1/advisories", token=self.officer_tok)
        self.assertEqual(len(listed["advisories"]), 1)


class TestRoutingOverHttp(Pr49HttpFixture):
    def setUp(self):
        super().setUp()
        self.enabled()
        self.notice, self.route = self.routed_notice()
        self.route_id = self.route["route_id"]

    def test_the_route_walk_is_served_step_by_step(self):
        status, delivered = self.call(
            "POST", f"/v1/advisory-routes/{self.route_id}/deliver", {},
            token=self.admin_tok)
        self.assertEqual(status, 200, delivered)
        self.assertEqual(delivered["status"], "DELIVERED")
        status, acked = self.call(
            "POST", f"/v1/advisory-routes/{self.route_id}/acknowledge", {},
            token=self.officer_tok)
        self.assertEqual(status, 200, acked)
        self.assertEqual(acked["acknowledged_by"], MEERA)
        status, resolved = self.call(
            "POST", f"/v1/advisory-routes/{self.route_id}/resolve",
            {"resolution": "Reviewed; no action required."}, token=self.officer_tok)
        self.assertEqual(status, 200, resolved)
        self.assertEqual(resolved["status"], "RESOLVED")

    def test_resolution_without_an_acknowledgement_is_refused(self):
        status, body = self.call(
            "POST", f"/v1/advisory-routes/{self.route_id}/resolve",
            {"resolution": "Assumed handled."}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ACKNOWLEDGEMENT_MISSING")

    def test_a_repeat_alert_is_served(self):
        status, repeat = self.call(
            "POST", f"/v1/advisory-routes/{self.route_id}/repeat",
            {"reason": "Duty desk asked again."}, token=self.admin_tok)
        self.assertEqual(status, 201, repeat)
        self.assertEqual(repeat["repeat_of"], self.route_id)

    def test_the_delivery_view_shows_one_active_version(self):
        status, delivery = self.call(
            "GET", f"/v1/advisories/{self.notice['notice_id']}/delivery",
            token=self.officer_tok)
        self.assertEqual(status, 200, delivery)
        self.assertEqual(delivery["active_count"], 1)
        self.assertEqual(len(delivery["routes"]), 1)

    def test_a_withdrawal_is_served_and_stops_further_routing(self):
        status, withdrawn = self.call(
            "POST", f"/v1/advisories/{self.notice['notice_id']}/withdraw",
            {"reason": "Provider withdrew it (AW-NOTE-14)."},
            token=self.admin_tok)
        self.assertEqual(status, 200, withdrawn)
        self.assertEqual(withdrawn["status"], "WITHDRAWN")
        self.assertTrue(withdrawn["notified_route_ids"])
        status, body = self.call(
            "POST", f"/v1/advisories/{self.notice['notice_id']}/route",
            {"duty_contact_id": self.duty}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "ADVISORY_NOT_ACTIVE")


class TestLinksEpisodesAndFeed(Pr49HttpFixture):
    def setUp(self):
        super().setUp()
        self.enabled()
        self.notice, self.route = self.routed_notice()

    def test_a_link_is_served_without_a_responsibility(self):
        status, link = self.call(
            "POST", f"/v1/advisories/{self.notice['notice_id']}/links",
            {"batch_id": self.batch,
             "basis": "Utility monitoring log ML-77 records the same pattern."},
            token=self.reviewer_tok)
        self.assertEqual(status, 201, link)
        self.assertIsNone(link["responsible_project"])
        self.assertFalse(link["labels_a_project_responsible"])

    def test_overlap_as_a_basis_is_refused_over_http(self):
        status, body = self.call(
            "POST", f"/v1/advisories/{self.notice['notice_id']}/links",
            {"batch_id": self.batch, "basis": "Same site, so probably related."},
            token=self.reviewer_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "BASIS_IS_NOT_EVIDENCE")

    def test_related_cases_are_overlaps_only(self):
        status, answer = self.call(
            "GET", f"/v1/advisories/{self.notice['notice_id']}/related-cases",
            token=self.reviewer_tok)
        self.assertEqual(status, 200, answer)
        self.assertFalse(answer["responsibility_assigned"])
        self.assertTrue(answer["unlinked_is_valid"])

    def test_an_episode_is_served_with_its_negative_lead_time(self):
        status, episode = self.call(
            "POST", "/v1/advisory-inbox/episodes",
            {"staffed_period": "2026-W52-days",
             "notice_id": self.notice["notice_id"],
             "existing_channel_at": iso_z(self.now - timedelta(hours=10)),
             "review_state": "COMPLETED", "action_required": True,
             "review_minutes": 18}, token=self.admin_tok)
        self.assertEqual(status, 201, episode)
        self.assertEqual(episode["lead_time_hours"], -8.0)
        self.assertTrue(episode["negative_lead_time"])
        status, report = self.call("GET", "/v1/advisory-inbox/report",
                                   token=self.officer_tok)
        self.assertEqual(status, 200, report)
        self.assertEqual(report["lead_time_hours"]["negative_count"], 1)
        self.assertFalse(report["lead_time_hours"]["hidden"])

    def test_the_issued_time_is_refused_as_a_new_channel_timestamp(self):
        status, body = self.call(
            "POST", "/v1/advisory-inbox/episodes",
            {"staffed_period": "2026-W52-days",
             "notice_id": self.notice["notice_id"],
             "existing_channel_at": iso_z(self.now - timedelta(hours=10)),
             "new_channel_at": self.notice["issued_at"],
             "review_minutes": 18}, token=self.admin_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LEAD_TIME_FROM_ISSUANCE")

    def test_the_feed_says_unavailable_and_cannot_lift_a_hold(self):
        status, stale = self.call(
            "GET", "/v1/advisory-inbox/feed?site=SITE-2&max_age_hours=1",
            token=self.officer_tok)
        self.assertEqual(status, 200, stale)
        self.assertFalse(stale["available"])
        self.assertEqual(stale["text"], "Monitoring information unavailable.")
        self.assertFalse(stale["can_remove_holds"])
        self.assertFalse(stale["satisfies_passport_check"])
        self.assertFalse(stale["affects_current_status"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
