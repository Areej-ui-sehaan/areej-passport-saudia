"""PR-40: comprehension, the offline receipt, official channels, participation.

A21 is a screen test: disconnect after a Marathi receipt, and no indicator may
still suggest current permission — while the duty contact must still be
findable. The receipt's permission list is therefore the thing under test, and
it is gated on *both* a positive status and a live connection.
"""
import re
import unittest
from unittest import mock

from app import cases, field, projects, signing, submissions
from app.errors import ApiError
from app.seed import ASHA, EPC_ORG, FARAH, ISSUER_ORG, KABIR, ROHAN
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


class TestCatalogue(FieldFixture):
    def test_the_screen_vocabulary_exists_in_both_languages(self):
        for locale in field.LOCALES:
            catalogue = field.strings(locale)
            self.assertEqual(set(catalogue), set(field.STRINGS))
            for key, value in catalogue.items():
                self.assertTrue(value.strip(), (locale, key))

    def test_the_marathi_receipt_is_written_in_marathi(self):
        marathi = field.strings("mr-IN")
        for key in ("receipt_title", "offline_notice", "duty_contact_label",
                    "permission_withheld"):
            self.assertTrue(DEVANAGARI.search(marathi[key]), key)
        english = field.strings("en-IN")
        self.assertFalse(DEVANAGARI.search(english["receipt_title"]))

    def test_an_unsupported_locale_is_refused_with_the_list(self):
        with self.assertRaises(ApiError) as ctx:
            field.strings("hi-IN")
        self.assertEqual(ctx.exception.code, "LOCALE_UNSUPPORTED")
        self.assertIn("mr-IN", ctx.exception.body("x")["allowed"])

    def test_every_locale_is_offered(self):
        self.assertEqual(set(field.LOCALES), {"en-IN", "mr-IN"})
        self.assertEqual(field.DEFAULT_LOCALE, "en-IN")


class TestReceipt(FieldFixture):
    def test_the_receipt_carries_the_case_the_words_and_the_contacts(self):
        view = self.receipt(locale="mr-IN")
        self.assertEqual(view["locale"], "mr-IN")
        self.assertEqual(view["batch_id"], self.batch_id)
        self.assertEqual(view["strings"]["receipt_title"], "पावती")
        self.assertIn("पावती", view["strings"]["receipt_title"])
        self.assertTrue(view["duty_contact"]["available"])
        self.assertIn("(fictional)", view["duty_contact"]["contact_ref"])
        self.assertTrue(view["official_channels"])
        self.assertTrue(all("fictional" in row["reference"].lower()
                            for row in view["official_channels"]))
        self.assertIn("does not grant permission",
                      self.receipt(locale="en-IN")["never_grants_permission"])

    def test_offline_removes_every_permission_indicator(self):
        online = self.receipt(online=True)
        offline = self.receipt(online=False)
        self.assertTrue(online["online"])
        self.assertFalse(online["stale"])
        self.assertFalse(offline["online"])
        self.assertTrue(offline["stale"])
        self.assertEqual(offline["permission_indicators"], [])
        self.assertEqual(offline["permission_withheld"],
                         field.STRINGS["permission_withheld"]["en-IN"])

    def test_offline_in_marathi_still_names_the_duty_contact(self):
        view = self.receipt(locale="mr-IN", online=False)
        self.assertTrue(DEVANAGARI.search(view["strings"]["offline_notice"]))
        self.assertTrue(view["duty_contact"]["available"])
        self.assertIn(view["duty_contact"]["channel"],
                      {"phone", "portal", "in_person", "radio"})
        self.assertIn("(fictional)", view["duty_contact"]["contact_ref"])

    def test_a_non_positive_status_shows_no_permission_even_online(self):
        view = self.receipt(online=True)
        self.assertNotIn(view["status"], field.POSITIVE_LEADING)
        self.assertEqual(view["permission_indicators"], [])
        self.assertIsNotNone(view["permission_withheld"])

    def test_a_positive_status_shows_one_indicator_online_and_none_offline(self):
        positive = {"status": "EXTERNAL_AUTHORIZATION_ON_FILE",
                    "basis_label": "Event-specific decision verified",
                    "revision_id": "REV-TEST", "revision_no": 1}
        with mock.patch.object(field.status, "compute_status",
                               return_value=positive):
            online = self.receipt(online=True)
            offline = self.receipt(online=False)
        self.assertEqual(len(online["permission_indicators"]), 1)
        indicator = online["permission_indicators"][0]
        self.assertEqual(indicator["leading"], "EXTERNAL_AUTHORIZATION_ON_FILE")
        self.assertEqual(indicator["basis"], "Event-specific decision verified")
        self.assertEqual(offline["permission_indicators"], [])
        self.assertIsNotNone(offline["permission_withheld"])

    def test_an_unknown_case_is_concealed(self):
        with self.assertRaises(ApiError) as ctx:
            field.receipt(self.store, self.admin, "BAT-GHOST")
        self.assertEqual(ctx.exception.status, 404)


class TestChannels(FieldFixture):
    def test_the_seeded_channels_are_official_and_referenced(self):
        rows = field.official_channels(self.store)
        self.assertTrue(rows)
        for row in rows:
            self.assertIn(row["purpose"], field.PURPOSES)
            self.assertIn(row["channel"], field.CHANNEL_NAMES)
            self.assertTrue(row["reference"])
        decisions = field.official_channels(self.store, purpose="decision")
        self.assertEqual([row["channel"] for row in decisions], ["portal"])

    def test_a_channel_is_declared_once_and_revised_in_place(self):
        declared = field.declare_channel(
            self.store, self.admin, purpose="grievance", channel="phone",
            reference="Grievance line +91-22-0000-0300 (fictional)",
            issued_by_org=EPC_ORG)
        self.assertEqual(declared["version"], 1)
        revised = field.declare_channel(
            self.store, self.admin, purpose="grievance", channel="phone",
            reference="Grievance line +91-22-0000-0301 (fictional)",
            issued_by_org=EPC_ORG)
        self.assertEqual(revised["version"], 2)
        self.assertEqual(revised["channel_id"], declared["channel_id"])

    def test_a_channel_declaration_is_validated(self):
        cases_ = [
            ({"purpose": "gossip"}, "VALIDATION_FAILED"),
            ({"channel": "pigeon"}, "VALIDATION_FAILED"),
            ({"reference": " "}, "MISSING_BASIS"),
            ({"issued_by_org": "ORG-GHOST"}, "ISSUER_ORG_UNKNOWN"),
        ]
        for override, code in cases_:
            with self.subTest(override=override):
                args = {"purpose": "records", "channel": "email",
                        "reference": "Records mailbox (fictional)",
                        "issued_by_org": EPC_ORG}
                args.update(override)
                with self.assertRaises(ApiError) as ctx:
                    field.declare_channel(self.store, self.admin, **args)
                self.assertEqual(ctx.exception.code, code)


class TestParticipation(FieldFixture):
    def test_the_seeded_case_is_counted_by_what_it_evidences(self):
        report = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(sum(report["counts"].values()), 1)
        self.assertTrue(report["uploads_do_not_count"])
        self.assertIn("jointly signed", report["summary"])
        modes = {row["mode"] for row in report["items"]}
        self.assertTrue(modes.issubset({mode for mode, _ in
                                        field.PARTICIPATION_MODES}))

    def test_an_uploaded_letter_never_makes_a_case_jointly_signed(self):
        before = field.participation(self.store, self.admin, self.pid)
        with self.store.tx() as conn:
            conn.execute(
                "INSERT INTO signed_artefacts(id,artefact_kind,issuer_org_id,"
                "issuer_ref,recorder_person_id,recorder_org_id,raw_digest,"
                "media_type,provider_ref,certificate_chain_digest,"
                "device_facts,validation_status,content_blob,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("ART-LETTER-1", "PARTY_ATTESTATION", "ORG-UTIL-DEMO",
                 "Receiver letter RL-1 (fictional)", FARAH, "ORG-EPC-DEMO",
                 "0" * 64, "application/pdf", "", "", "unknown", "pending",
                 "letter", "2026-12-27T00:00:00Z"))
        after = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(before["counts"], after["counts"])
        self.assertEqual(before["counts"]["jointly_signed"], 0)
        self.assertGreaterEqual(after["uploaded_artefacts"], 1)

    def test_a_sealed_revision_with_a_verified_decision_is_jointly_signed(self):
        projects.set_party(self.store, self.admin, self.pid, "ehs_lead", {
            "organisation_id": EPC_ORG,
            "delegation_ref": "Delegation roster DEMO-ROSTER-1 (fictional)"})
        projects.set_party(self.store, self.admin, self.pid,
                           "consent_holder", {
                               "organisation_id": "ORG-DEV-DEMO",
                               "legal_name_snapshot": "Konkan Data Estates LLP "
                                                      "(fictional)",
                               "delegation_ref": "Delegation roster "
                                                 "DEMO-ROSTER-1 (fictional)"})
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
            external_ref="EXT-P1 (fictional)")
        signing.verify_decision(self.store, self.records, decision["id"])
        report = field.participation(self.store, self.admin, self.pid)
        self.assertEqual(report["counts"]["jointly_signed"], 1)
        row = [item for item in report["items"]
               if item["batch_id"] == batch["id"]][0]
        self.assertEqual(row["mode"], "jointly_signed")
        self.assertTrue(row["sealed"])

    def test_an_unknown_project_is_concealed(self):
        with self.assertRaises(ApiError) as ctx:
            field.participation(self.store, self.admin, "PRJ-GHOST")
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
