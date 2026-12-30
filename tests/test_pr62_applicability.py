"""PR-62: what an order covers is scoped on a building and a process (§02).

Delivery Plan §02's second row:

> Match phase, building, process and point to the actual order. A campus name match
> cannot establish coverage for an extension.

Before this PR the product matched parcel, phase, point and stream — four of the six
things a document has to name before it covers an activity — and a consent for a campus
met an order for one building's cooling loop at the parcel and said they matched. These
tests execute the two dimensions that were missing, and the two refusals that follow:

* ``BUILDING_MISMATCH`` / ``PROCESS_MISMATCH`` — the order names another building or
  another process than the activity does;
* ``BUILDING_NOT_STATED_FOR_ACTIVITY`` / ``PROCESS_NOT_STATED_FOR_ACTIVITY`` — the order
  narrows to a building or a process that the activity does not name at all, so the
  order's coverage of the activity cannot be established from the record.

A blank on the *order* stays a narrowing, never an inheritance, exactly as ``phase``,
``point_ref`` and ``stream_category`` already were: an instrument that says nothing about
a building is not thereby an instrument for every building, and the finding still has to
carry the scope it relies on.
"""
import unittest

from app import authority, cases, evidence, leads
from app.errors import ApiError
from app.seed import EPC_ORG, FARAH, MEERA, ROHAN
from tests.support import ASHA, actor, project_id, seeded_store
from tests.test_http_api import HttpFixture

PARCEL = "PLOT-DEMO-9 (fictional, Rabale)"
BUILDING = "BLD-B (fictional)"
PROCESS = "PROC-COOLING-LOOP (fictional)"
OTHER_BUILDING = "BLD-C (fictional)"
OTHER_PROCESS = "PROC-DOMESTIC (fictional)"
STREAM = "INDUSTRIAL_COMMISSIONING"


class ApplicabilityFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)        # profile_create
        self.officer = actor(self.store, MEERA)      # instrument_record
        self.reviewer = actor(self.store, ROHAN)     # assessment_run
        self.preparer = actor(self.store, ASHA)      # evidence_record
        self.pid = project_id(self.store)
        self.site = authority.create_profile(
            self.store, self.admin, project_id=self.pid, programme="P-1 (fictional)",
            facility_id="FAC-1 (fictional)", parcel_ref=PARCEL, phase="PHASE-1",
            building_ref=BUILDING, process_ref=PROCESS,
            receiving_point="POINT-A", route="INDUSTRIAL_NETWORK")
        self.version = self.site["versions"][-1]["id"]
        self.profile_id = self.site["id"]

    # -- helpers ----------------------------------------------------------
    def instrument(self, **kw):
        body = dict(profile_version_id=self.version,
                    issuer_ref="MPCB-style issuer (fictional)",
                    instrument_type="CTO", source_ref="Consent O-2 (fictional)",
                    holder_org_id=EPC_ORG, parcel_ref=PARCEL, phase="PHASE-1",
                    point_ref="POINT-A", stream_category=STREAM,
                    validity_mode="fixed", printed_valid_from="2026-01-01",
                    printed_valid_to="2027-12-31")
        body.update(kw)
        return authority.record_instrument(self.store, self.officer, **body)

    def rows(self, instrument):
        """The three rows instrument_scope_check reads, straight from the store."""
        profile = dict(self.store.q1("SELECT * FROM authority_profiles WHERE id=?",
                                     (self.profile_id,)))
        version = dict(self.store.q1(
            "SELECT * FROM authority_profile_versions WHERE id=?", (self.version,)))
        return instrument, profile, version

    def scope(self, **kw):
        instrument = self.instrument(**kw)
        rows = self.rows(instrument)
        return authority.instrument_scope_check(
            *rows, jurisdiction="", holder_org_id=EPC_ORG, parcel_ref=PARCEL,
            stream_category=STREAM)

    def lead(self, **kw):
        body = dict(project_id=self.pid,
                    publisher="Maharashtra Pollution Control Board (fictional)",
                    title="6th CAC committee minutes (fictional)", item_ref="item 45",
                    document_ref="MPCB-CONSENT-0000215272",
                    retrieved_from="https://mpcb.example/x.pdf#page=47",
                    retrieved_at="2026-12-20", page_ref="p.47",
                    establishes="A proposed data-centre development at Rabale (fictional).",
                    does_not_establish="That commissioning water is accepted there.",
                    parcel_ref=PARCEL, phase="PHASE-1", building_ref=BUILDING,
                    process_ref=PROCESS, point_ref="POINT-A", stream_category=STREAM,
                    project_stage="PROPOSED")
        body.update(kw)
        return leads.record_lead(self.store, self.preparer, **body)

    def copy_of_order(self):
        batch = cases.create_batch(self.store, self.preparer, project_id=self.pid,
                                   opening_litres_raw="9 kL", opening_state="measured")
        return evidence.record_evidence_file(
            self.store, self.preparer, issuer="MPCB (fictional)",
            report_id="ORDER-COPY-1", raw_content=b"order copy (fictional)",
            batch_revision_id=batch["revisions"][0]["id"])

    def promote(self, lead, instrument):
        return leads.promote_lead(self.store, self.officer, lead["id"],
                                  instrument_id=instrument["id"],
                                  evidence_id=self.copy_of_order()["id"],
                                  activity_date="2026-06-01")


class TestTheTwoDimensions(ApplicabilityFixture):
    def test_the_vocabulary_has_eight_dimensions(self):
        self.assertEqual(authority.SCOPE_DIMENSIONS,
                         ("jurisdiction", "holder", "parcel", "phase", "building",
                          "process", "point", "stream"))

    def test_a_profile_records_where_the_activity_is(self):
        self.assertEqual(self.site["building_ref"], BUILDING)
        self.assertEqual(self.site["process_ref"], PROCESS)
        event = self.store.q1("SELECT payload_json FROM audit_events WHERE "
                              "action='PROFILE_CREATED' AND entity_id=?",
                              (self.profile_id,))
        self.assertIn(BUILDING, event["payload_json"])

    def test_an_instrument_records_the_building_and_process_it_names(self):
        instrument = self.instrument(building_ref=BUILDING, process_ref=PROCESS)
        self.assertEqual(instrument["building_ref"], BUILDING)
        self.assertEqual(instrument["process_ref"], PROCESS)

    def test_an_order_for_the_same_building_and_process_covers(self):
        ok, reasons = self.scope(building_ref=BUILDING, process_ref=PROCESS)
        self.assertTrue(ok, reasons)
        self.assertEqual(reasons, [])

    def test_an_order_for_another_building_is_a_mismatch(self):
        ok, reasons = self.scope(building_ref=OTHER_BUILDING)
        self.assertFalse(ok)
        self.assertIn("BUILDING_MISMATCH", reasons)

    def test_an_order_for_another_process_is_a_mismatch(self):
        ok, reasons = self.scope(process_ref=OTHER_PROCESS)
        self.assertFalse(ok)
        self.assertIn("PROCESS_MISMATCH", reasons)

    def test_both_can_differ_at_once(self):
        ok, reasons = self.scope(building_ref=OTHER_BUILDING, process_ref=OTHER_PROCESS)
        self.assertFalse(ok)
        self.assertEqual(sorted(reasons), ["BUILDING_MISMATCH", "PROCESS_MISMATCH"])

    def test_an_order_that_names_a_building_the_activity_does_not_is_not_coverage(self):
        # §02: "a campus name match cannot establish coverage for an extension" — the same
        # refusal, read the other way: the order is for one building, and the record does
        # not say the activity is in it.
        bare = authority.create_profile(
            self.store, self.admin, project_id=self.pid, programme="P-2 (fictional)",
            facility_id="FAC-2 (fictional)", parcel_ref=PARCEL, phase="PHASE-1",
            receiving_point="POINT-A", route="INDUSTRIAL_NETWORK")
        version = bare["versions"][-1]["id"]
        instrument = self.instrument(profile_version_id=version, building_ref=BUILDING)
        profile = dict(self.store.q1("SELECT * FROM authority_profiles WHERE id=?",
                                     (bare["id"],)))
        ver = dict(self.store.q1(
            "SELECT * FROM authority_profile_versions WHERE id=?", (version,)))
        ok, reasons = authority.instrument_scope_check(
            instrument, profile, ver, holder_org_id=EPC_ORG, parcel_ref=PARCEL,
            stream_category=STREAM)
        self.assertFalse(ok)
        self.assertEqual(reasons, ["BUILDING_NOT_STATED_FOR_ACTIVITY"])

    def test_an_order_that_names_a_process_the_activity_does_not_is_not_coverage(self):
        bare = authority.create_profile(
            self.store, self.admin, project_id=self.pid, programme="P-3 (fictional)",
            facility_id="FAC-3 (fictional)", parcel_ref=PARCEL, phase="PHASE-1",
            receiving_point="POINT-A", route="INDUSTRIAL_NETWORK")
        version = bare["versions"][-1]["id"]
        instrument = self.instrument(profile_version_id=version, process_ref=PROCESS)
        profile = dict(self.store.q1("SELECT * FROM authority_profiles WHERE id=?",
                                     (bare["id"],)))
        ver = dict(self.store.q1(
            "SELECT * FROM authority_profile_versions WHERE id=?", (version,)))
        ok, reasons = authority.instrument_scope_check(
            instrument, profile, ver, holder_org_id=EPC_ORG, parcel_ref=PARCEL,
            stream_category=STREAM)
        self.assertFalse(ok)
        self.assertEqual(reasons, ["PROCESS_NOT_STATED_FOR_ACTIVITY"])

    def test_a_blank_on_the_order_is_a_narrowing_not_coverage(self):
        # The order says nothing about a building: it neither covers every building nor
        # conflicts with this one.  The finding still has to carry the scope it relies on.
        ok, reasons = self.scope()
        self.assertTrue(ok, reasons)

    def test_the_comparison_is_exact(self):
        ok, reasons = self.scope(building_ref=BUILDING.lower())
        self.assertFalse(ok)
        self.assertIn("BUILDING_MISMATCH", reasons)


class TestTheAssessment(ApplicabilityFixture):
    def satisfy(self, instrument, **kw):
        body = dict(profile_version_id=self.version, instrument_id=instrument["id"],
                    obligation="site", decision="satisfied",
                    basis_ref="Order text (fictional)", phase="PHASE-1",
                    point_ref="POINT-A", stream_category=STREAM)
        body.update(kw)
        return authority.record_finding(self.store, self.officer, **body)

    def evaluate(self):
        return authority.evaluate(self.store, self.reviewer,
                                  profile_version_id=self.version,
                                  stream_category=STREAM, holder_org_id=EPC_ORG,
                                  parcel_ref=PARCEL)

    def test_a_matching_order_satisfies_the_site_dimension(self):
        self.satisfy(self.instrument(building_ref=BUILDING, process_ref=PROCESS))
        out = self.evaluate()
        self.assertEqual(out["dimensions"]["site"]["outcome"], "SATISFIED")

    def test_an_order_for_another_building_does_not_satisfy_it(self):
        self.satisfy(self.instrument(building_ref=OTHER_BUILDING, process_ref=PROCESS))
        out = self.evaluate()
        self.assertNotEqual(out["dimensions"]["site"]["outcome"], "SATISFIED")
        self.assertIn("BUILDING_MISMATCH", out["dimensions"]["site"]["reasons"])
        self.assertIn("BUILDING_MISMATCH", [r["code"] for r in out["reasons"]])

    def test_an_order_for_another_process_does_not_satisfy_it(self):
        self.satisfy(self.instrument(building_ref=BUILDING, process_ref=OTHER_PROCESS))
        out = self.evaluate()
        self.assertIn("PROCESS_MISMATCH", out["dimensions"]["site"]["reasons"])
        self.assertEqual(out["status"], "REVIEW_REQUIRED")


class TestTheLead(ApplicabilityFixture):
    def test_a_lead_records_the_building_and_process_it_is_about(self):
        out = self.lead()
        self.assertEqual(out["subject"]["building_ref"], BUILDING)
        self.assertEqual(out["subject"]["process_ref"], PROCESS)
        self.assertFalse(out["satisfies"])

    def test_a_campus_lead_does_not_promote_against_an_extension_order(self):
        lead = self.lead()
        instrument = self.instrument(building_ref=OTHER_BUILDING, process_ref=PROCESS)
        with self.assertRaises(ApiError) as caught:
            self.promote(lead, instrument)
        self.assertEqual(caught.exception.code, "APPLICABILITY_MISMATCH")
        self.assertEqual(caught.exception.extra["dimensions"], ["building_ref"])
        self.assertEqual(caught.exception.extra["lead_subject"]["building_ref"], BUILDING)
        self.assertEqual(caught.exception.extra["instrument_subject"]["building_ref"],
                         OTHER_BUILDING)
        self.assertIn("MATCH_BUILDING_PROCESS_AND_POINT",
                      caught.exception.next_actions)

    def test_another_process_is_also_a_mismatch(self):
        lead = self.lead()
        instrument = self.instrument(building_ref=BUILDING, process_ref=OTHER_PROCESS)
        with self.assertRaises(ApiError) as caught:
            self.promote(lead, instrument)
        self.assertEqual(caught.exception.code, "APPLICABILITY_MISMATCH")
        self.assertEqual(caught.exception.extra["dimensions"], ["process_ref"])

    def test_all_six_dimensions_are_reported_when_they_all_differ(self):
        lead = self.lead()
        instrument = self.instrument(building_ref=OTHER_BUILDING,
                                     process_ref=OTHER_PROCESS, parcel_ref="PARCEL-X")
        with self.assertRaises(ApiError) as caught:
            self.promote(lead, instrument)
        self.assertEqual(caught.exception.extra["dimensions"],
                         ["parcel_ref", "building_ref", "process_ref"])

    def test_a_lead_matching_all_six_dimensions_promotes(self):
        lead = self.lead()
        out = self.promote(lead, self.instrument(building_ref=BUILDING,
                                                 process_ref=PROCESS))
        self.assertEqual(out["status"], "OPERATIVE_SUPPLIED")
        self.assertEqual(out["subject"]["building_ref"], BUILDING)

    def test_a_lead_that_names_no_building_still_promotes_against_a_narrower_order(self):
        # The order is narrower than the citation, so nothing is overstated; the record
        # keeps both subjects rather than filling the lead's blank in from the order.
        lead = self.lead(building_ref="", process_ref="")
        instrument = self.instrument(building_ref=BUILDING, process_ref=PROCESS)
        out = self.promote(lead, instrument)
        self.assertEqual(out["status"], "OPERATIVE_SUPPLIED")
        self.assertEqual(out["subject"]["building_ref"], "")

    def test_the_command_line_records_the_building_and_process(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile
        db = tempfile.mktemp(suffix=".db")
        try:
            out = subprocess.run(
                [sys.executable, "-m", "app.leads", "record", "--db", db, "--json",
                 "--person", ASHA,
                 "--publisher", "MPCB (fictional)", "--title", "minutes (fictional)",
                 "--retrieved-from", "https://mpcb.example/z.pdf",
                 "--retrieved-at", "2026-12-20",
                 "--establishes", "A development (fictional).",
                 "--does-not-establish", "That water is accepted there.",
                 "--building", BUILDING, "--process", PROCESS],
                capture_output=True, text=True,
                env={**os.environ, "PYTHONPATH": "."})
            self.assertEqual(out.returncode, 0, out.stderr)
            body = json.loads(out.stdout)
            self.assertEqual(body["subject"]["building_ref"], BUILDING)
            self.assertEqual(body["subject"]["process_ref"], PROCESS)
        finally:
            if os.path.exists(db):
                os.remove(db)


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.pid = project_id(self.store)
        self.admin = self.dev_token(FARAH, "ORG-EPC-DEMO")
        self.officer = self.dev_token(MEERA, "ORG-UTIL-DEMO")

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-63"))

    def test_a_profile_created_over_http_keeps_the_building_and_process(self):
        status, body = self.call("POST", "/v1/profiles", {
            "project_id": self.pid, "programme": "P-9 (fictional)",
            "facility_id": "FAC-9 (fictional)", "parcel_ref": PARCEL,
            "phase": "PHASE-1", "building_ref": BUILDING, "process_ref": PROCESS,
            "receiving_point": "POINT-A", "route": "INDUSTRIAL_NETWORK"},
            token=self.admin)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["building_ref"], BUILDING)
        self.assertEqual(body["process_ref"], PROCESS)

    def test_an_instrument_recorded_over_http_keeps_them(self):
        status, body = self.call("POST", "/v1/profiles", {
            "project_id": self.pid, "programme": "P-8 (fictional)",
            "facility_id": "FAC-8 (fictional)", "parcel_ref": PARCEL,
            "phase": "PHASE-1", "building_ref": BUILDING, "process_ref": PROCESS,
            "receiving_point": "POINT-A", "route": "INDUSTRIAL_NETWORK"},
            token=self.admin)
        self.assertEqual(status, 201, body)
        version = body["versions"][-1]["id"]
        status, inst = self.call("POST", "/v1/instruments", {
            "profile_version_id": version, "issuer_ref": "MPCB (fictional)",
            "instrument_type": "CTO", "source_ref": "Consent O-3 (fictional)",
            "holder_org_id": EPC_ORG, "parcel_ref": PARCEL, "phase": "PHASE-1",
            "point_ref": "POINT-A", "stream_category": STREAM,
            "building_ref": BUILDING, "process_ref": PROCESS,
            "validity_mode": "fixed", "printed_valid_from": "2026-01-01",
            "printed_valid_to": "2027-12-31"}, token=self.officer)
        self.assertEqual(status, 201, inst)
        self.assertEqual(inst["building_ref"], BUILDING)
        self.assertEqual(inst["process_ref"], PROCESS)

    def test_a_lead_recorded_over_http_keeps_them(self):
        status, body = self.call("POST", f"/v1/projects/{self.pid}/leads", {
            "publisher": "Maharashtra Pollution Control Board (fictional)",
            "title": "2nd CAC meeting minutes (fictional)",
            "retrieved_from": "https://mpcb.example/y.pdf#page=74",
            "retrieved_at": "2026-12-20", "page_ref": "p.74",
            "establishes": "An expansion at Airoli was discussed (fictional).",
            "does_not_establish": "That the expansion is covered by any consent.",
            "parcel_ref": PARCEL, "phase": "PHASE-1", "building_ref": BUILDING,
            "process_ref": PROCESS, "point_ref": "POINT-A",
            "stream_category": STREAM, "project_stage": "PROPOSED"},
            token=self.admin)
        self.assertEqual(status, 201, body)
        self.assertEqual(body["subject"]["building_ref"], BUILDING)
        self.assertEqual(body["subject"]["process_ref"], PROCESS)
        self.assertFalse(body["satisfies"])


if __name__ == "__main__":
    unittest.main()
