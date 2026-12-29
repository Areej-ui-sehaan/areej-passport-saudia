"""PR-40 / A21: what the screen may still say after the connection drops.

The existing PR-40 tests check that the receipt renders in Marathi and that an
offline receipt carries no permission indicator.  This file is about the
*discipline* behind that, which is where a field screen silently goes wrong:

* the catalogue is complete per screen key, so "Marathi" cannot mean "Marathi
  with three English labels nobody noticed";
* the duty contact is resolved *at an instant*, so a test cannot pass at 09:00
  and fail at 02:00, and "nobody is staffed" still yields somebody to call;
* official-channel references are issued, dated, versioned and go stale;
* a device bundle records what was issued and carries no permission at all;
* participation is counted from acts — a sealed revision plus a verified
  *authorisation* on exactly that revision — and an uploaded letter is named as
  excluded evidence instead of quietly not being counted.
"""
import re
import unittest

from app import cases, field, projects, signing, submissions
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR
from tests.support import actor, project_id, seeded_store

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
DEST = "Utility review desk (fictional)"


class FieldFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.records = actor(self.store, KABIR)
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)
        self.batch_id = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]

    def receipt(self, **kw):
        kw.setdefault("locale", "en-IN")
        return field.receipt(self.store, self.admin, self.batch_id, **kw)

    def jointly_signed_case(self, decision_offset_hours=0):
        """A case that really is jointly signed: a seal and an authorisation."""
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid, "consent_holder", {
            "organisation_id": "ORG-DEV-DEMO",
            "legal_name_snapshot": "Konkan Data Estates LLP (fictional)",
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=self.pid,
                                   opening_litres_raw="12 kL",
                                   opening_state="measured")
        revision_id = batch["revisions"][0]["id"]
        cases.set_quantity(self.store, self.preparer, revision_id=revision_id,
                           raw="12 kL", state="measured",
                           measurement_source="Tank gauge (fictional)")
        cases.set_declaration_assertion(self.store, self.preparer,
                                        revision_id=revision_id,
                                        assertion="none")
        submissions.seal_revision(self.store, self.preparer,
                                  revision_id=revision_id, destination=DEST)
        decision = signing.record_decision(
            self.store, self.preparer, revision_id=revision_id,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-DISCIPLINE-1 (fictional)")
        signing.verify_decision(self.store, self.records, decision["id"])
        if decision_offset_hours:
            sealed_at = self.store.q1(
                "SELECT sealed_at FROM submissions WHERE revision_id=?",
                (revision_id,))["sealed_at"]
            from datetime import timedelta
            from app.util import iso_z, parse_instant
            later = iso_z(parse_instant(sealed_at, "sealed_at")
                          + timedelta(hours=decision_offset_hours))
            with self.store.tx() as conn:
                conn.execute("UPDATE decisions SET created_at=? WHERE id=?",
                             (later, decision["id"]))
        return {"batch_id": batch["id"], "revision_id": revision_id,
                "decision_id": decision["id"]}

    def upload_letter(self, revision_id=None, kind="PARTY_ATTESTATION"):
        artefact_id = f"ART-LETTER-{field.new_id('X')}"
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO signed_artefacts(id,artefact_kind,issuer_org_id,"
                "issuer_ref,recorder_person_id,recorder_org_id,raw_digest,"
                "media_type,provider_ref,certificate_chain_digest,device_facts,"
                "validation_status,content_blob,batch_revision_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (artefact_id, kind, "ORG-UTIL-DEMO",
                 "Receiver letter RL-DISCIPLINE (fictional)", FARAH, EPC_ORG,
                 "0" * 64, "application/pdf", "", "", "unknown", "pending",
                 "letter", revision_id, "2026-12-20T00:00:00Z"))
        return artefact_id


# ------------------------------------------------------------------ catalogue --
class TestCatalogueIsComplete(FieldFixture):
    def test_every_locale_fills_every_screen_key(self):
        report = field.catalogue_report()
        self.assertTrue(report["complete"], report["locales"])
        for code, entry in report["locales"].items():
            with self.subTest(locale=code):
                self.assertEqual(entry["missing"], [])
                self.assertEqual(entry["blank"], [])
                self.assertTrue(entry["renderable"])

    def test_marathi_does_not_borrow_an_english_label(self):
        mr = field.strings("mr-IN")
        en = field.strings("en-IN")
        for key in field.RECEIPT_KEYS:
            with self.subTest(key=key):
                self.assertTrue(DEVANAGARI.search(mr[key]), (key, mr[key]))
                self.assertNotEqual(mr[key], en[key], key)

    def test_a_locale_that_is_absent_is_refused_not_half_translated(self):
        with self.assertRaises(ApiError) as ctx:
            field.strings("ta-IN")
        self.assertEqual(ctx.exception.code, "LOCALE_UNSUPPORTED")
        self.assertEqual(set(ctx.exception.extra["allowed"]), set(field.LOCALES))


# -------------------------------------------------------------------- offline --
class TestOfflineWithdrawsPermission(FieldFixture):
    def _positive(self, leading="EXTERNAL_AUTHORIZATION_ON_FILE"):
        return {"status": leading, "basis_label": "Basis (fictional)",
                "revision_id": "REV-1", "revision_no": 1}

    def test_offline_says_so_in_the_readers_language(self):
        view = self.receipt(locale="mr-IN", online=False)
        self.assertEqual(view["permission_indicators"], [])
        self.assertEqual(view["permission_withheld"],
                         field.strings("mr-IN")["permission_withheld"])
        self.assertTrue(view["stale"])
        self.assertTrue(DEVANAGARI.search(view["permission_withheld"]))

    def test_offline_keeps_the_record_but_strips_every_mark_of_now(self):
        view = self.receipt(online=False)
        self.assertFalse(view["status_is_current"])
        self.assertEqual(view["status_state"], "RECORDED_ONLY")
        self.assertEqual(view["recorded_status"], view["status"])
        self.assertIsNotNone(view["status_as_recorded_at"])
        self.assertFalse(view["permission_claim"]["claimable"])
        self.assertIn("permission_indicators", view["withdrawn_offline"])
        self.assertIn("status", view["withdrawn_offline"])

    def test_a_positive_status_shows_permission_online_only(self):
        from unittest import mock
        with mock.patch.object(field.status, "compute_status",
                               return_value=self._positive()):
            online = self.receipt(online=True)
            offline = self.receipt(online=False, locale="mr-IN")
        self.assertEqual(len(online["permission_indicators"]), 1)
        self.assertTrue(online["status_is_current"])
        self.assertEqual(online["withdrawn_offline"], [])
        self.assertEqual(offline["permission_indicators"], [])
        self.assertFalse(offline["permission_claim"]["claimable"])

    def test_a_status_that_is_not_positive_never_shows_an_indicator(self):
        from unittest import mock
        with mock.patch.object(field.status, "compute_status",
                               return_value={"status": "NO_DECISION",
                                             "basis_label": None}):
            online = self.receipt(online=True)
        self.assertEqual(online["permission_indicators"], [])
        self.assertTrue(online["permission_withheld"])


# --------------------------------------------------------------- duty contact --
class TestTheDutyContactIsStillFindable(FieldFixture):
    def test_a_lookup_at_a_staffed_hour_is_answered_from_the_roster(self):
        found = field.find_contact(self.store, at="2026-12-27T10:00:00+05:30")
        self.assertTrue(found["available"])
        self.assertEqual(found["steps"][0]["step"], "staffed_now")
        self.assertIn("(fictional)", found["contact"]["contact_ref"])
        self.assertTrue(found["contact"]["attested"] in (True, False))

    def test_outside_staffed_hours_the_answer_is_the_next_window_not_nothing(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET staffed_from=?, "
                         "staffed_to=?", ("09:00", "18:00"))
        found = field.find_contact(self.store, at="2026-12-27T23:30:00+05:30")
        self.assertFalse(found["available"])
        opening = [step for step in found["steps"]
                   if step["step"] == "next_window"][0]
        self.assertTrue(opening["found"])
        self.assertEqual(opening["opens_at_local"], "2026-12-28T09:00:00+05:30")
        self.assertIn("(fictional)", opening["contact"]["contact_ref"])
        self.assertIn("utility_owner", found["escalation_groups"])
        self.assertTrue(found["escalation_groups"])
        self.assertIn("official_channel",
                      [step["step"] for step in found["steps"]])

    def test_the_receipt_carries_the_contact_it_could_still_reach(self):
        with self.store.tx() as conn:
            conn.execute("UPDATE operations_contacts SET staffed_from=?, "
                         "staffed_to=?", ("09:00", "18:00"))
        view = self.receipt(locale="mr-IN", online=False,
                            at="2026-12-27T23:30:00+05:30")
        self.assertFalse(view["duty_contact"]["available"])
        self.assertIsNotNone(view["duty_contact"]["next"])
        self.assertIn("(fictional)",
                      view["duty_contact"]["next"]["contact"]["contact_ref"])
        self.assertEqual(view["find_contact"]["order"][0], "staffed_now")

    def test_a_receipt_at_a_fixed_instant_does_not_depend_on_the_wall_clock(self):
        early = self.receipt(at="2026-12-27T02:15:00+05:30")["duty_contact"]
        late = self.receipt(at="2026-12-27T02:15:00+05:30")["duty_contact"]
        self.assertEqual(early["available"], late["available"])
        self.assertEqual(early["contact_ref"] if early["available"] else None,
                         late["contact_ref"] if late["available"] else None)


# ----------------------------------------------------------- official channels --
class TestOfficialChannelsAreDatedAndVersioned(FieldFixture):
    def declare(self, **kw):
        args = {"purpose": "notification", "channel": "portal",
                "reference": "Board notice PCB/A21 (fictional)",
                "issued_by_org": EPC_ORG,
                "labels": {"en-IN": "Board notice (fictional)",
                           "mr-IN": "मंडळ सूचना (काल्पनिक)"},
                "checked_at": "2026-12-01T00:00:00Z"}
        args.update(kw)
        return field.declare_channel(self.store, self.admin, **args)

    def test_a_reference_names_its_issuer_reference_version_and_date(self):
        row = self.declare()
        self.assertEqual(row["issued_by_org"], EPC_ORG)
        self.assertTrue(row["reference"])
        self.assertEqual(row["version"], 1)
        self.assertEqual(row["version_label"], "v1")
        self.assertEqual(row["checked_at"], "2026-12-01T00:00:00Z")

    def test_redeclaring_the_same_channel_versions_it_rather_than_duplicating(self):
        first = self.declare()
        second = self.declare(reference="Board notice PCB/A21 rev 2 (fictional)")
        self.assertEqual(second["channel_id"], first["channel_id"])
        self.assertEqual(second["version"], 2)
        self.assertIn("rev 2", second["reference"])

    def test_an_old_reference_is_marked_stale(self):
        self.declare(checked_at="2025-01-01T00:00:00Z")
        report = field.channels_report(self.store, locale="mr-IN",
                                       purpose="notification")
        row = [item for item in report["items"]
               if item["channel"] == "portal"][0]
        self.assertTrue(row["stale"])
        self.assertGreater(row["age_days"], field.CHANNEL_STALE_DAYS)
        self.assertEqual(row["label"], "मंडळ सूचना (काल्पनिक)")

    def test_a_label_in_a_locale_that_does_not_exist_is_refused(self):
        with self.assertRaises(ApiError) as ctx:
            self.declare(labels={"ta-IN": "x"})
        self.assertEqual(ctx.exception.code, "LOCALE_UNSUPPORTED")

    def test_a_reference_without_a_date_uses_the_declaration_time(self):
        row = self.declare(checked_at=None)
        self.assertTrue(row["checked_at"])
        self.assertFalse(row["stale"])


# --------------------------------------------------------------- offline bundle --
class TestTheBundleIsWhatWasIssued(FieldFixture):
    def issue(self, **kw):
        args = {"batch_ids": [self.batch_id], "locales": ["mr-IN", "en-IN"]}
        args.update(kw)
        return field.issue_offline_bundle(self.store, self.admin, **args)

    def test_a_bundle_carries_no_permission_and_no_current_status(self):
        bundle = self.issue()
        self.assertFalse(bundle["carries_permission"])
        for receipt_ in bundle["payload"]["receipts"]:
            self.assertNotIn("permission_indicators", receipt_)
            self.assertNotIn("permission_withheld", receipt_)
            self.assertNotIn("status", receipt_)
            self.assertIn("recorded_status", receipt_)
            self.assertIn("duty_contact", receipt_)

    def test_a_bundle_names_the_locales_and_its_expiry(self):
        bundle = self.issue()
        self.assertEqual(bundle["locales"], ["mr-IN", "en-IN"])
        self.assertEqual(bundle["payload"]["issued_for_locales"],
                         ["mr-IN", "en-IN"])
        self.assertTrue(bundle["expires_at"] > bundle["as_of"])
        self.assertEqual(bundle["payload"]["cache_contract"]["never_cached"],
                         ["permission_indicators", "permission_withheld",
                          "status"])

    def test_the_digest_pins_the_payload_as_issued(self):
        bundle = self.issue()
        ok = field.verify_offline_bundle(self.store, self.admin,
                                         bundle_id=bundle["bundle_id"],
                                         digest=bundle["digest"])
        self.assertTrue(ok["usable"])
        self.assertTrue(ok["digest_matches_record"])
        altered = field.verify_offline_bundle(self.store, self.admin,
                                              bundle_id=bundle["bundle_id"],
                                              digest="sha256:" + "0" * 64)
        self.assertFalse(altered["usable"])
        self.assertFalse(altered["digest_matches_supplied"])

    def test_an_expired_bundle_is_refused_rather_than_downgraded(self):
        bundle = self.issue(at="2026-01-01T00:00:00Z")
        check = field.verify_offline_bundle(self.store, self.admin,
                                            bundle_id=bundle["bundle_id"])
        self.assertTrue(check["expired"])
        self.assertFalse(check["usable"])
        self.assertTrue(check["digest_matches_record"])

    def test_a_bundle_needs_at_least_one_batch_and_a_real_locale(self):
        with self.assertRaises(ApiError) as ctx:
            self.issue(batch_ids=[])
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        with self.assertRaises(ApiError) as ctx:
            self.issue(locales=["ta-IN"])
        self.assertEqual(ctx.exception.code, "LOCALE_UNSUPPORTED")

    def test_a_bundle_may_not_span_two_projects(self):
        other = projects.create_project(
            self.store, self.admin, name="Second site (fictional)")
        batch = cases.create_batch(self.store, self.preparer,
                                   project_id=other["id"],
                                   opening_litres_raw="5 kL",
                                   opening_state="measured")
        with self.assertRaises(ApiError) as ctx:
            self.issue(batch_ids=[self.batch_id, batch["id"]])
        self.assertEqual(ctx.exception.code, "BUNDLE_SPAN")

    def test_only_an_administrator_may_issue_a_bundle(self):
        with self.assertRaises(ApiError) as ctx:
            field.issue_offline_bundle(self.store, self.preparer,
                                       batch_ids=[self.batch_id],
                                       locales=["en-IN"])
        self.assertEqual(ctx.exception.status, 403)
        self.assertIn(ctx.exception.code, {"ACTION_NOT_PERMITTED",
                                           "OUT_OF_SCOPE"})


# --------------------------------------------------------------- participation --
class TestParticipationCountsActsNotUploads(FieldFixture):
    def test_an_uploaded_letter_is_excluded_by_name_not_merely_uncounted(self):
        case = self.jointly_signed_case()
        before = field.participation(self.store, self.admin, self.pid)
        letter = self.upload_letter(case["revision_id"])
        after = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(before["counts"], after["counts"])
        self.assertEqual(after["counts"]["jointly_signed"], 1)
        named = {item["artefact_id"] for item in after["excluded_artefacts"]}
        self.assertIn(letter, named)
        entry = [item for item in after["excluded_artefacts"]
                 if item["artefact_id"] == letter][0]
        self.assertEqual(entry["batch_id"], case["batch_id"])
        self.assertFalse(entry["counted"])
        self.assertEqual(after["excluded_upload_count"],
                         len(after["excluded_artefacts"]))

    def test_a_verified_decision_that_is_not_an_authorisation_does_not_count(self):
        case = self.jointly_signed_case()
        other = self.jointly_signed_case()
        before = field.participation(self.store, self.admin, self.pid)
        receipt_decision = signing.record_decision(
            self.store, self.preparer, revision_id=case["revision_id"],
            intent="RECEIPT", issuer_org_id=ISSUER_ORG)
        signing.verify_decision(self.store, self.records,
                                receipt_decision["id"])
        after = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(after["counts"], before["counts"])
        row = [item for item in after["items"]
               if item["batch_id"] == case["batch_id"]][0]
        self.assertIn(receipt_decision["id"],
                      row["non_authorising_decisions"])
        self.assertEqual(row["verified_decisions"], 2)
        self.assertEqual(row["authorisation_decisions"], 1)
        self.assertTrue(other)

    def test_a_verified_authorisation_on_another_revision_does_not_count(self):
        case = self.jointly_signed_case()
        before = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(before["counts"]["jointly_signed"], 1)
        second = cases.add_revision(self.store, self.preparer,
                                    batch_id=case["batch_id"],
                                    change_reason="Correction (fictional)")["id"]
        self.assertNotEqual(second, case["revision_id"])
        decision = signing.record_decision(
            self.store, self.preparer, revision_id=second,
            intent="EXTERNAL_AUTHORISATION", issuer_org_id=ISSUER_ORG,
            external_ref="EXT-OTHER-REV (fictional)")
        signing.verify_decision(self.store, self.records, decision["id"])
        after = field.participation(self.store, self.admin, self.pid)
        row = [item for item in after["items"]
               if item["batch_id"] == case["batch_id"]][0]
        # Two verified authorisations now exist, but only the one on the sealed
        # revision is a signature on what was sealed.
        self.assertEqual(row["authorisation_decisions"], 2)
        self.assertEqual(after["counts"]["jointly_signed"], 1)
        self.assertEqual(row["counted_revision"], case["revision_id"])
        self.assertEqual(after["counted_revisions"], [case["revision_id"]])


    def test_performance_is_reported_for_every_mode(self):
        self.jointly_signed_case(decision_offset_hours=30)
        report = field.participation(self.store, self.admin, self.pid)
        performance = report["performance"]
        self.assertEqual(set(performance["by_mode"]),
                         {"jointly_signed", "attested_only", "observed_only",
                          "unconfirmed"})
        joint = performance["by_mode"]["jointly_signed"]
        self.assertEqual(joint["cases"], 1)
        self.assertTrue(joint["with_sealed_revision"])
        self.assertTrue(joint["with_verified_authorisation"])
        self.assertEqual(joint["median_hours_seal_to_decision"], 30.0)
        self.assertEqual(joint["measured_cases"], 1)
        self.assertTrue(joint["needs_external_action"])
        self.assertEqual(performance["cases"], len(report["items"]))
        self.assertAlmostEqual(
            sum(entry["share"] for entry in performance["by_mode"].values()),
            1.0, places=4)
        self.assertEqual(performance["slowest_mode"], "jointly_signed")
        self.assertEqual(performance["excluded_uploads"],
                         report["uploaded_artefacts"])

    def test_a_mode_with_no_measured_case_reports_null_not_zero(self):
        field.participation(self.store, self.admin, self.pid)
        # The seeded case is attested only: no authorisation, so no elapsed time.
        report = field.participation(self.store, self.admin, self.pid)
        attested = report["performance"]["by_mode"]["attested_only"]
        self.assertEqual(attested["cases"], 1)
        self.assertIsNone(attested["median_hours_seal_to_decision"])
        self.assertEqual(attested["measured_cases"], 0)

    def test_the_counted_rule_is_published_with_the_number(self):
        report = field.participation(self.store, self.admin, self.pid)
        rule = report["counted_rule"]
        self.assertEqual(rule["decision_intents"], ["EXTERNAL_AUTHORISATION"])
        self.assertEqual(rule["verification_status"], "verified")
        self.assertIn("uploads", report["rules"]["never_counts"])
        self.assertTrue(report["uploads_do_not_count"])


# ------------------------------------------------------------------- over HTTP --
from tests.test_http_pr24 import Pr24HttpFixture  # noqa: E402  (fixture import)


class Pr40HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1("SELECT id FROM batches LIMIT 1")["id"]


class TestFieldSurface(Pr40HttpFixture):
    def test_the_catalogue_reports_every_locale_renderable(self):
        status, body = self.call("GET", "/v1/field/catalogue",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["complete"], body["locales"])
        self.assertEqual(set(body["locales"]), set(field.LOCALES))

    def test_an_offline_marathi_receipt_over_http_carries_no_permission(self):
        with self.store.tx() as conn:   # a roster that is closed at 23:30
            conn.execute("UPDATE operations_contacts SET staffed_from=?, "
                         "staffed_to=?", ("09:00", "18:00"))
        status, body = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}"
                   "?locale=mr-IN&online=false&at=2026-12-27T23:30:00%2B05:30",
            token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["permission_indicators"], [])
        self.assertEqual(body["status_state"], "RECORDED_ONLY")
        self.assertTrue(body["stale"])
        self.assertFalse(body["duty_contact"]["available"])
        self.assertEqual(body["duty_contact"]["next"]["opens_at_local"],
                         "2026-12-28T09:00:00+05:30")
        self.assertEqual(body["find_contact"]["order"][0], "staffed_now")

    def test_an_unsupported_locale_over_http_lists_what_is_allowed(self):
        status, body = self.call(
            "GET", f"/v1/field/receipts/{self.batch_id}?locale=ta-IN",
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "LOCALE_UNSUPPORTED")
        self.assertEqual(set(body["allowed"]), set(field.LOCALES))

    def test_a_bundle_is_issued_and_verified_over_http(self):
        status, bundle = self.call(
            "POST", "/v1/field/bundles",
            {"batch_ids": [self.batch_id], "locales": ["mr-IN"]},
            token=self.admin_tok)
        self.assertEqual(status, 201, bundle)
        self.assertFalse(bundle["carries_permission"])
        status, check = self.call(
            "POST", f"/v1/field/bundles/{bundle['bundle_id']}/verify",
            {"digest": bundle["digest"]}, token=self.admin_tok)
        self.assertEqual(status, 200, check)
        self.assertTrue(check["usable"])
        status, refused = self.call(
            "POST", f"/v1/field/bundles/{bundle['bundle_id']}/verify",
            {"digest": "sha256:" + "0" * 64}, token=self.admin_tok)
        self.assertEqual(status, 200, refused)
        self.assertFalse(refused["usable"])

    def test_performance_by_mode_is_on_its_own_route(self):
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/participation/performance",
            token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body["performance"]["by_mode"]),
                         {"jointly_signed", "attested_only", "observed_only",
                          "unconfirmed"})
        self.assertTrue(body["uploads_do_not_count"])
        self.assertEqual(sum(body["counts"].values()), 1)

    def test_a_channel_reference_is_declared_with_labels_and_a_date(self):
        status, row = self.call(
            "POST", "/v1/field/channels",
            {"purpose": "notification", "channel": "portal",
             "reference": "Board notice PCB/A21 (fictional)",
             "issued_by_org": EPC_ORG,
             "labels": {"mr-IN": "मंडळ सूचना (काल्पनिक)"},
             "checked_at": "2026-12-01T00:00:00Z"}, token=self.admin_tok)
        self.assertEqual(status, 201, row)
        self.assertEqual(row["version"], 1)
        self.assertEqual(row["labels"]["mr-IN"], "मंडळ सूचना (काल्पनिक)")
        self.assertFalse(row["stale"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
