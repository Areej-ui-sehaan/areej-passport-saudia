"""PR-55 — reading the customer's own commissioning register (Delivery Plan §01).

§01 asks the first customer to be able to show "*an actual commissioning register*",
with six attributes per event and a refusal recorded as a valid business outcome.
The product could produce that register one case at a time; it could not start from
one. These tests are about the read:

* the sheet is parsed honestly — headers aliased and named, absent columns reported,
  a malformed row refused rather than reinterpreted;
* a site label has to be *proved* against the project before a row is read, and a
  row naming another site is refused;
* every imported row becomes a **draft** case through the product's own use-cases —
  no submission, no signature, no approval, nothing manufactured;
* refused rows stay in the table with their reasons, and refusals are counted;
* the same bytes are one import, a caller's digest is checked rather than trusted,
  and a dry run creates nothing;
* the listing answers §01 per case and says what the register does *not* record.
"""
from __future__ import annotations

import unittest

from app import register, status
from app.errors import ApiError
from app.seed import ASHA, FARAH
from tests.support import actor, project_id, seeded_store
from tests.test_http_pr31 import Pr31HttpFixture

LABEL = "TTC-DC1"
HEADER = ("Event Ref,Site,Phase,Route,Acceptor Party,Evidence Ref,"
          "Final Quantity,Outcome,Date")


NAMED_HEADER = HEADER + ",Responsible Person"


def named_sheet(*rows) -> str:
    return "\n".join([NAMED_HEADER, *rows]) + "\n"


def sheet(*rows) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


GOOD = ("EV-001,TTC-DC1,PHASE-1,North outfall to CETP,network_controller,"
        '"Gauge log GL-9, lab cert LC-1",12 kL,accepted,2026-11-02')


class RegisterFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.operator = actor(self.store, FARAH)
        self.pid = project_id(self.store)

    # -- helpers ---------------------------------------------------------
    def read(self, text, **kwargs):
        kwargs.setdefault("site_label", LABEL)
        kwargs.setdefault("source_name", "register.csv")
        return register.import_register(self.store, self.operator,
                                        project_id=self.pid, content=text,
                                        **kwargs)

    def batches(self) -> int:
        return self.store.q1("SELECT COUNT(*) AS c FROM batches")["c"]

    def case_for(self, event_ref):
        row = self.store.q1(
            "SELECT * FROM register_rows WHERE event_ref=?", (event_ref,))
        return self.store.q1("SELECT * FROM batches WHERE id=?",
                             (row["batch_id"],)) if row else None

    def refusal(self, text=None, **kwargs):
        with self.assertRaises(ApiError) as caught:
            self.read(text if text is not None else "", **kwargs)
        return caught.exception


class TheSheetIsRead(RegisterFixture):
    """Headers, quoting and the shape of the file — before anything is created."""

    def test_common_header_spellings_resolve_to_canonical_columns(self):
        parsed = register.parse_register(
            "Event ID,Plant,Stage,Discharge Route,Accepting Party,"
            "Evidence At Decision,Volume,UOM,Result,Event Date\n"
            "EV-1,TTC-DC1,PHASE-1,North,network_controller,GL-9,12,kL,accepted,"
            "2026-11-02\n")
        self.assertEqual(parsed["index"]["event_ref"], 0)
        self.assertEqual(parsed["index"]["site"], 1)
        self.assertEqual(parsed["index"]["quantity"], 6)
        self.assertEqual(parsed["index"]["unit"], 7)
        self.assertEqual(
            parsed["absent_columns"],
            ["event_purpose", "source", "boundary", "responsible_person", "note"])

    def test_unknown_columns_are_named_rather_than_dropped(self):
        report = self.read(sheet(GOOD).replace(
            HEADER, HEADER + ",Contractor Remarks,Weather"))
        self.assertEqual(report["unmapped_columns"],
                         ["Contractor Remarks", "Weather"])

    def test_a_bom_crlf_sheet_and_blank_lines_are_read(self):
        text = ("\ufeff" + sheet(GOOD).replace("\n", "\r\n") +
                "\r\n\r\n")
        report = self.read(text)
        self.assertEqual(report["rows_total"], 1)
        self.assertEqual(report["rows_imported"], 1)

    def test_a_quoted_comma_stays_one_cell(self):
        report = self.read(sheet(GOOD), include_rows=True)
        self.assertIn("Gauge log GL-9, lab cert LC-1",
                      report["rows"][0]["raw"])

    def test_a_missing_required_column_is_refused_before_any_row(self):
        error = self.refusal("Event Ref,Site,Final Quantity\nEV-1,"
                             "TTC-DC1,12 kL\n")
        self.assertEqual(error.code, "REGISTER_COLUMNS_MISSING")
        self.assertIn("outcome", error.extra["missing"])
        self.assertEqual(self.batches(), 1)  # only the seeded fixture

    def test_a_duplicated_field_is_refused(self):
        error = self.refusal("Event Ref,Event ID,Site,Final Quantity,"
                             "Acceptor Party,Outcome\nEV-1,EV-1,TTC-DC1,12 kL,"
                             "network_controller,accepted\n")
        self.assertEqual(error.code, "REGISTER_COLUMNS_DUPLICATED")

    def test_a_sheet_with_no_header_is_refused(self):
        error = self.refusal("")
        self.assertEqual(error.code, "REGISTER_HEADER_MISSING")

    def test_a_file_that_is_not_utf8_is_refused_rather_than_guessed(self):
        error = self.refusal(b"Event Ref,Site,Final Quantity,Acceptor Party,"
                             b"Outcome\nEV-1,TTC-DC1,4 kL,ehs_lead,accepted \xa3\n")
        self.assertEqual(error.code, "REGISTER_NOT_UTF8")

    def test_a_file_over_the_stated_size_limit_is_refused(self):
        error = self.refusal("x" * (register.MAX_BYTES + 1))
        self.assertEqual(error.code, "REGISTER_TOO_LARGE")
        self.assertEqual(error.extra["limit_bytes"], register.MAX_BYTES)

    def test_a_row_that_does_not_match_the_header_width_is_refused(self):
        report = self.read(sheet(
            "EV-1,TTC-DC1,PHASE-1,North,network_controller,GL-9,12 kL,accepted,"
            "2026-11-02,extra,more"), include_rows=True)
        self.assertEqual(report["rows"][0]["state"], "REFUSED")
        self.assertIn("ROW_WIDTH_MISMATCH",
                      [e["code"] for e in report["rows"][0]["errors"]])


class TheSiteLabelIsProved(RegisterFixture):
    """A whole file for another site, and a single row for another site."""

    def test_the_project_name_facility_and_asset_ids_all_prove_the_label(self):
        project = self.store.q1("SELECT * FROM projects WHERE id=?",
                                (self.pid,))
        labels = register.site_labels(self.store, dict(project))
        for label in (project["name"], "TTC-DC1", "T-9", "Tank T-9", "P-2"):
            with self.subTest(label=label):
                self.assertIn(register.norm_label(label), labels)

    def test_an_unproved_label_is_refused_before_a_row_is_read(self):
        before = self.batches()
        error = self.refusal(sheet(GOOD), site_label="SOME-OTHER-CETP")
        self.assertEqual(error.code, "SITE_LABEL_NOT_THIS_PROJECT")
        self.assertIn("TTC-DC1", error.extra["allowed_labels"])
        self.assertEqual(self.batches(), before)
        self.assertEqual(self.store.q1(
            "SELECT COUNT(*) AS c FROM register_imports")["c"], 0)

    def test_a_row_naming_another_site_is_refused_and_counted(self):
        report = self.read(sheet(
            GOOD,
            "EV-002,OTHER-CETP,PHASE-1,South,network_controller,GL-9,4 kL,"
            "accepted,2026-11-03"), include_rows=True)
        self.assertEqual(report["state"], "IMPORTED")
        self.assertEqual((report["rows_imported"], report["rows_refused"]), (1, 1))
        refused = report["rows"][1]
        self.assertEqual(refused["state"], "REFUSED")
        self.assertEqual([e["code"] for e in refused["errors"]],
                         ["SITE_NOT_THIS_PROJECT"])
        self.assertEqual(refused["errors"][0]["row_site"], "OTHER-CETP")


class TheImportCreatesDraftCases(RegisterFixture):
    """One row becomes one draft case: nothing is submitted, signed or approved."""

    def test_a_good_row_becomes_a_draft_case_with_its_quantity(self):
        report = self.read(sheet(GOOD))
        self.assertEqual((report["rows_imported"], report["rows_refused"]), (1, 0))
        batch = self.case_for("EV-001")
        self.assertEqual(batch["status"], "draft")
        self.assertEqual(batch["event_purpose"], "COMMISSIONING_DISCHARGE")
        quantity = self.store.q1(
            "SELECT * FROM batch_quantities WHERE revision_id=("
            "SELECT id FROM batch_revisions WHERE batch_id=?)", (batch["id"],))
        self.assertEqual((quantity["requested_raw"], quantity["requested_litres"]),
                         ("12 kL", "12000"))
        self.assertEqual(quantity["measurement_source"], "register EV-001")

    def test_the_import_manufactures_no_submission_signature_or_approval(self):
        tables = ("submissions", "signatures", "decisions", "closeout_runs",
                  "pilot_approvals", "status_snapshots")
        before = {t: self.store.q1(f"SELECT COUNT(*) AS c FROM {t}")["c"]
                  for t in tables}
        self.read(sheet(GOOD))
        for table in tables:
            with self.subTest(table=table):
                self.assertEqual(self.store.q1(
                    f"SELECT COUNT(*) AS c FROM {table}")["c"], before[table])

    def test_the_imported_case_is_a_real_case_the_product_can_status(self):
        self.read(sheet(GOOD))
        batch = self.case_for("EV-001")
        out = status.compute_status(self.store, self.operator, batch["id"])
        self.assertEqual(out["batch_id"], batch["id"])
        self.assertIn("meaning", out)
        self.assertTrue(out["meaning"])

    def test_a_zero_quantity_is_the_zero_state_not_a_missing_number(self):
        self.read(sheet(
            "EV-010,TTC-DC1,PHASE-1,North,network_controller,GL-9,0 kL,refused,"
            "2026-11-02"))
        batch = self.case_for("EV-010")
        self.assertEqual(batch["opening_state"], "unknown")
        quantity = self.store.q1(
            "SELECT * FROM batch_quantities WHERE revision_id=("
            "SELECT id FROM batch_revisions WHERE batch_id=?)", (batch["id"],))
        self.assertEqual((quantity["state"], quantity["requested_litres"]),
                         ("zero", "0"))

    def test_a_refused_or_withdrawn_event_is_stored_as_a_valid_outcome(self):
        report = self.read(sheet(
            "EV-020,TTC-DC1,PHASE-1,North,network_controller,GL-9,4.5 kL,"
            "refused,2026-11-02",
            "EV-021,TTC-DC1,PHASE-1,North,destination_operator,,7 kL,"
            "withdrawn,2026-11-03",
            "EV-022,TTC-DC1,PHASE-1,North,ehs_lead,GL-9,2 kL,unknown,2026-11-04"))
        self.assertEqual(report["by_outcome"],
                         {"refused": 1, "withdrawn": 1, "unknown": 1})
        self.assertEqual(report["rows_refused"], 0)

    def test_declined_is_read_as_refused_and_the_mapping_is_reported(self):
        report = self.read(sheet(
            "EV-030,TTC-DC1,PHASE-1,North,network_controller,GL-9,4 kL,"
            "declined,2026-11-02"), include_rows=True)
        row = report["rows"][0]
        self.assertEqual(row["outcome"], "refused")
        self.assertEqual(row["mapped"], {"outcome": "refused"})

    def test_a_blank_outcome_is_not_an_acceptance(self):
        report = self.read(sheet(
            "EV-040,TTC-DC1,PHASE-1,North,network_controller,GL-9,4 kL,,"
            "2026-11-02"), include_rows=True)
        self.assertEqual(report["rows_refused"], 1)
        self.assertEqual([e["code"] for e in report["rows"][0]["errors"]],
                         ["OUTCOME_NOT_RECORDED"])
        self.assertIn("unknown", report["rows"][0]["errors"][0]["message"])

    def test_an_unknown_acceptor_is_refused_with_the_vocabulary(self):
        report = self.read(sheet(
            "EV-050,TTC-DC1,PHASE-1,North,the_board,GL-9,4 kL,accepted,"
            "2026-11-02"), include_rows=True)
        error = report["rows"][0]["errors"][0]
        self.assertEqual(error["code"], "ACCEPTOR_PARTY_UNKNOWN")
        self.assertIn("network_controller", error["allowed"])

    def test_a_quantity_that_contradicts_its_own_unit_column_is_refused(self):
        report = self.read(
            "Event Ref,Site,Final Quantity,Unit,Acceptor Party,Outcome\n"
            "EV-065,TTC-DC1,12 kL,L,network_controller,accepted\n",
            include_rows=True)
        self.assertEqual([e["code"] for e in report["rows"][0]["errors"]],
                         ["QUANTITY_UNIT_CONFLICT"])

    def test_a_bare_number_and_its_unit_column_are_joined(self):
        report = self.read(
            "Event Ref,Site,Final Quantity,Unit,Acceptor Party,Outcome\n"
            "EV-066,TTC-DC1,12,kL,network_controller,accepted\n",
            include_rows=True)
        self.assertEqual(report["rows"][0]["quantity_litres"], "12000")
        self.assertEqual(report["rows"][0]["quantity_raw"], "12 kL")

    def test_a_rate_is_not_a_final_quantity(self):
        report = self.read(sheet(
            "EV-060,TTC-DC1,PHASE-1,North,network_controller,GL-9,120 KLD,"
            "accepted,2026-11-02"), include_rows=True)
        self.assertEqual([e["code"] for e in report["rows"][0]["errors"]],
                         ["QUANTITY_IS_A_RATE"])

    def test_a_date_that_is_not_a_calendar_date_is_refused(self):
        report = self.read(sheet(
            "EV-070,TTC-DC1,PHASE-1,North,network_controller,GL-9,4 kL,"
            "accepted,next Tuesday"), include_rows=True)
        self.assertEqual([e["code"] for e in report["rows"][0]["errors"]],
                         ["OCCURRED_ON_NOT_A_DATE"])

    def test_a_repeated_event_reference_names_the_first_line(self):
        report = self.read(sheet(GOOD, GOOD), include_rows=True)
        self.assertEqual(report["rows_refused"], 1)
        second = report["rows"][1]
        self.assertEqual([e["code"] for e in second["errors"]],
                         ["EVENT_REF_DUPLICATED"])
        self.assertEqual(second["errors"][0]["first_line"], 2)
        self.assertEqual(report["duplicate_refs"][0]["first_line"], 2)

    def test_a_named_person_that_does_not_resolve_is_kept_as_text_not_as_fact(self):
        report = self.read(named_sheet(
            "EV-080,TTC-DC1,PHASE-1,North,network_controller,GL-9,4 kL,"
            "accepted,2026-11-02,R. Sharma"), include_rows=True)
        row = report["rows"][0]
        self.assertEqual(row["state"], "IMPORTED")
        self.assertEqual([w["code"] for w in row["warnings"]],
                         ["RESPONSIBLE_PERSON_UNRESOLVED"])
        stored = self.store.q1("SELECT * FROM register_rows WHERE event_ref=?",
                               ("EV-080",))
        self.assertEqual(stored["responsible_person"], "R. Sharma")
        self.assertIsNone(self.case_for("EV-080")["responsible_person_id"])

    def test_a_person_that_resolves_is_named_on_the_case(self):
        self.read(named_sheet(
            "EV-090,TTC-DC1,PHASE-1,North,network_controller,GL-9,4 kL,"
            "accepted,2026-11-02," + ASHA))
        self.assertEqual(self.case_for("EV-090")["responsible_person_id"], ASHA)


class TheImportIsIdempotentAndAudited(RegisterFixture):
    def test_the_same_bytes_are_one_import(self):
        first = self.read(sheet(GOOD))
        before = self.batches()
        again = self.read(sheet(GOOD))
        self.assertTrue(again["idempotent"])
        self.assertFalse(first["idempotent"])
        self.assertEqual(again["import_id"], first["import_id"])
        self.assertEqual(self.batches(), before)

    def test_another_spelling_of_the_same_site_is_still_one_import(self):
        first = self.read(sheet(GOOD))
        before = self.batches()
        again = self.read(sheet(GOOD), site_label="ttc dc1")
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["import_id"], first["import_id"])
        self.assertEqual(self.batches(), before)

    def test_the_same_bytes_under_a_different_valid_label_are_refused(self):
        first = self.read(sheet(GOOD))
        before = self.batches()
        project = self.store.q1("SELECT name FROM projects WHERE id=?",
                                (self.pid,))["name"]
        with self.assertRaises(ApiError) as caught:
            self.read(sheet(GOOD), site_label=project)
        self.assertEqual(caught.exception.code, "IMPORT_LABEL_CONFLICT")
        self.assertEqual(caught.exception.extra["existing_import"],
                         first["import_id"])
        self.assertEqual(self.batches(), before)

    def test_different_bytes_are_a_second_import(self):
        first = self.read(sheet(GOOD))
        second = self.read(sheet(GOOD.replace("12 kL", "12.5 kL")))
        self.assertNotEqual(first["import_id"], second["import_id"])
        self.assertEqual(self.batches(), 3)  # seeded + two rows

    def test_a_caller_supplied_digest_is_checked_not_trusted(self):
        error = self.refusal(sheet(GOOD), content_sha256="deadbeef")
        self.assertEqual(error.code, "CONTENT_DIGEST_MISMATCH")
        self.assertIn("computed_digest", error.extra)

    def test_the_computed_digest_is_the_bytes_read(self):
        report = self.read(sheet(GOOD))
        from app.util import sha256_hex
        self.assertEqual(report["content_digest"],
                         sha256_hex(sheet(GOOD).encode("utf-8")))

    def test_a_dry_run_creates_no_case_and_says_what_would_happen(self):
        before = self.batches()
        report = self.read(sheet(GOOD), dry_run=True)
        self.assertEqual(report["state"], "DRY_RUN")
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["rows_would_import"], 1)
        self.assertEqual(report["rows_imported"], 0)
        self.assertEqual(self.batches(), before)

    def test_a_dry_run_after_a_real_import_names_the_import_it_matches(self):
        real = self.read(sheet(GOOD))
        rehearsal = self.read(sheet(GOOD), dry_run=True)
        self.assertEqual(rehearsal["already_imported"], real["import_id"])
        self.assertEqual(rehearsal["state"], "DRY_RUN")

    def test_an_empty_sheet_with_only_a_header_is_stored_as_empty(self):
        report = self.read(HEADER + "\n")
        self.assertEqual((report["state"], report["rows_total"]), ("EMPTY", 0))
        self.assertEqual(self.batches(), 1)

    def test_every_import_and_row_appends_to_the_audit_chain(self):
        self.read(sheet(GOOD, "EV-002,TTC-DC1,PHASE-1,North,ehs_lead,GL-9,"
                             "4 kL,,2026-11-02"))
        actions = [row["action"] for row in self.store.q(
            "SELECT action FROM audit_events ORDER BY seq")]
        for action in ("REGISTER_IMPORT_STARTED", "REGISTER_IMPORTED",
                       "REGISTER_ROW_IMPORTED", "REGISTER_ROW_REFUSED"):
            self.assertIn(action, actions)
        self.assertTrue(self.store.verify_chain())

    def test_the_absent_columns_are_named_on_the_import(self):
        report = self.read(sheet(GOOD))
        self.assertNotIn("phase", report["absent_columns"])
        self.assertNotIn("route", report["absent_columns"])
        thin = self.read("Event Ref,Site,Final Quantity,Acceptor Party,Outcome\n"
                         "EV-099,TTC-DC1,4 kL,network_controller,accepted\n",
                         source_name="thin.csv")
        for name in ("phase", "route", "evidence_ref", "occurred_on"):
            self.assertIn(name, thin["absent_columns"])
        self.assertEqual(thin["unrecorded"]["phase"], 1)


class TheRegisterListing(RegisterFixture):
    """`GET /v1/projects/{id}/cases` — §01's six attributes, and the gaps."""

    def setUp(self):
        super().setUp()
        self.read(sheet(
            GOOD,
            "EV-002,TTC-DC1,,,destination_operator,,0 kL,withdrawn,2026-11-03",
            "EV-003,TTC-DC1,PHASE-2,South,ehs_lead,CERT-3,4.5 kL,unknown,"
            "2026-11-04"))

    def test_every_case_in_the_project_is_listed_with_its_provenance(self):
        listing = register.list_cases(self.store, self.operator, self.pid)
        self.assertEqual(listing["count"], 4)  # three imported + the seed case
        self.assertEqual(listing["imported"], 3)
        by_ref = {c["register"]["event_ref"]: c for c in listing["cases"]
                  if c["imported"]}
        self.assertEqual(sorted(by_ref), ["EV-001", "EV-002", "EV-003"])
        self.assertEqual(by_ref["EV-001"]["register"]["acceptor_party"],
                         "network_controller")
        self.assertEqual(by_ref["EV-001"]["register"]["evidence_ref"],
                         "Gauge log GL-9, lab cert LC-1")
        self.assertEqual(by_ref["EV-001"]["register"]["phase"], "PHASE-1")

    def test_a_case_that_did_not_arrive_by_import_is_listed_as_such(self):
        listing = register.list_cases(self.store, self.operator, self.pid)
        seeded = [c for c in listing["cases"] if not c["imported"]]
        self.assertEqual(len(seeded), 1)
        self.assertIsNone(seeded[0]["register"])
        self.assertEqual(seeded[0]["status"], "draft")

    def test_the_listing_counts_what_the_register_does_not_record(self):
        listing = register.list_cases(self.store, self.operator, self.pid)
        self.assertEqual(listing["unrecorded"]["phase"], 1)
        self.assertEqual(listing["unrecorded"]["route"], 1)
        self.assertEqual(listing["unrecorded"]["evidence_ref"], 1)
        self.assertEqual(listing["unrecorded"]["acceptor_party"], 0)

    def test_outcomes_and_import_filters_are_applied(self):
        refused = register.list_cases(self.store, self.operator, self.pid,
                                      outcome="withdrawn")
        self.assertEqual(refused["count"], 1)
        self.assertEqual(refused["cases"][0]["register"]["event_ref"], "EV-002")
        seeded_only = register.list_cases(self.store, self.operator, self.pid,
                                          imported=False)
        self.assertEqual(seeded_only["count"], 1)
        self.assertEqual(seeded_only["imported"], 0)

    def test_the_quantity_of_an_imported_case_is_reported_with_its_litres(self):
        listing = register.list_cases(self.store, self.operator, self.pid)
        case = [c for c in listing["cases"]
                if (c["register"] or {}).get("event_ref") == "EV-001"][0]
        self.assertEqual(case["quantity"]["raw"], "12 kL")
        self.assertEqual(case["quantity"]["litres"], "12000")

    def test_an_import_is_retrievable_with_its_rows_and_refusals(self):
        imports = register.list_imports(self.store, self.operator, self.pid)
        self.assertEqual(len(imports["items"]), 1)
        one = register.get_import(self.store, self.operator, self.pid,
                                  imports["items"][0]["import_id"])
        self.assertEqual(len(one["rows"]), 3)
        self.assertEqual(one["rule"], register.RULE)
        with self.assertRaises(ApiError) as caught:
            register.get_import(self.store, self.operator, self.pid, "IMP-NOPE")
        self.assertEqual(caught.exception.status, 404)


class TheReleaseMarker(Pr31HttpFixture):
    """The register ships with the marker the rest of the surface reports."""

    def test_the_health_marker_names_this_release(self):
        status_code, body = self.call("GET", "/health")
        self.assertEqual((status_code, body["release"]), (200, "pr-55"))


class TheRegisterOverHttp(Pr31HttpFixture):
    def body(self, text, **overrides):
        body = {"site_label": LABEL, "source_name": "sheet.csv", "content": text}
        body.update(overrides)
        return body

    def test_the_import_is_posted_read_and_listed(self):
        status_code, report = self.call(
            "POST", f"/v1/projects/{self.pid}/register/imports",
            self.body(sheet(GOOD)), token=self.admin_tok)
        self.assertEqual(status_code, 201, report)
        self.assertEqual(report["rows_imported"], 1)
        self.assertEqual(report["state"], "IMPORTED")

        status_code, listed = self.call(
            "GET", f"/v1/projects/{self.pid}/register/imports",
            token=self.records_tok)
        self.assertEqual(status_code, 200, listed)
        self.assertEqual(len(listed["items"]), 1)

        status_code, one = self.call(
            "GET", f"/v1/projects/{self.pid}/register/imports/"
                   f"{report['import_id']}", token=self.records_tok)
        self.assertEqual(status_code, 200, one)
        self.assertEqual(one["rows"][0]["event_ref"], "EV-001")

    def test_a_repeated_post_is_200_and_the_same_import(self):
        first = self.call("POST", f"/v1/projects/{self.pid}/register/imports",
                          self.body(sheet(GOOD)), token=self.admin_tok)[1]
        status_code, again = self.call(
            "POST", f"/v1/projects/{self.pid}/register/imports",
            self.body(sheet(GOOD)), token=self.admin_tok)
        self.assertEqual(status_code, 200, again)
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["import_id"], first["import_id"])

    def test_a_missing_field_and_a_bad_site_are_refusals_not_silences(self):
        status_code, body = self.call(
            "POST", f"/v1/projects/{self.pid}/register/imports",
            {"site_label": LABEL}, token=self.admin_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "REGISTER_FIELD_MISSING"))
        status_code, body = self.call(
            "POST", f"/v1/projects/{self.pid}/register/imports",
            self.body(sheet(GOOD), site_label="ELSEWHERE"), token=self.admin_tok)
        self.assertEqual((status_code, body["code"]),
                         (422, "SITE_LABEL_NOT_THIS_PROJECT"))

    def test_a_role_without_batch_create_cannot_read_a_sheet_in(self):
        status_code, body = self.call(
            "POST", f"/v1/projects/{self.pid}/register/imports",
            self.body(sheet(GOOD)), token=self.records_tok)
        self.assertEqual(status_code, 403, body)

    def test_a_project_the_caller_cannot_see_is_concealed(self):
        status_code, body = self.call(
            "GET", "/v1/projects/PRJ-NOT-MINE/cases", token=self.records_tok)
        self.assertEqual((status_code, body["code"]), (404, "NOT_FOUND"))

    def test_the_listing_is_served_with_its_gaps(self):
        self.call("POST", f"/v1/projects/{self.pid}/register/imports",
                  self.body(sheet(GOOD)), token=self.admin_tok)
        status_code, listing = self.call(
            "GET", f"/v1/projects/{self.pid}/cases", token=self.records_tok)
        self.assertEqual(status_code, 200, listing)
        self.assertEqual(listing["imported"], 1)
        self.assertEqual(listing["count"], 2)
        filtered = self.call(
            "GET", f"/v1/projects/{self.pid}/cases?imported=no",
            token=self.records_tok)[1]
        self.assertEqual(filtered["imported"], 0)
        self.assertEqual(filtered["count"], 1)
        bad_limit = self.call(
            "GET", f"/v1/projects/{self.pid}/cases?limit=0",
            token=self.records_tok)
        self.assertEqual((bad_limit[0], bad_limit[1]["code"]),
                         (422, "LIMIT_NOT_POSITIVE"))

    def test_an_import_of_another_project_is_not_visible_here(self):
        report = self.call("POST", f"/v1/projects/{self.pid}/register/imports",
                           self.body(sheet(GOOD)), token=self.admin_tok)[1]
        status_code, body = self.call(
            "GET", f"/v1/projects/PRJ-NOT-MINE/register/imports/"
                   f"{report['import_id']}", token=self.records_tok)
        self.assertEqual(status_code, 404, body)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
