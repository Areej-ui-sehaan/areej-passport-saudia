"""PR-33 / A14: the instrument, scoped on six dimensions.

PRD §06/§32 row PR-33 asks that an instrument be scoped to jurisdiction,
holder, parcel, phase, point and stream; that fixed and continuing validity be
distinguished; that supersession, cancellation, exemptions and unresolved
transition each be their own fact; and (A14) that an expired-looking historical
order plus a generic continuing-validity rule require a *documented scope
determination* — with a blank expiry never passing.

These tests are written against the codes rather than the prose: each one names
the code that a reviewer would see, because the point of the module is that a
refusal is specific enough to act on.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from app import authority
from app.errors import ApiError
from app.seed import DEV_ORG, EPC_ORG, ISSUER_ORG
from tests.support import (ASHA, MEERA, ROHAN, actor, current_version_id,
                           project_id, seeded_store)

STREAM = "INDUSTRIAL_COMMISSIONING"
JURISDICTION = "IN-MH (fictional)"
PARCEL = "PLOT-DEMO-9 (fictional, Rabale)"


class InstrumentFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        # The seeded assessment carries the A14 fixture.  These tests work on a
        # fresh profile version so that their reason codes are their own; the
        # fixture itself is asserted in TestTheFixtureAndTheReader.
        self.seeded_version_id = current_version_id(self.store)
        self.version_id = authority.supersede_profile(
            self.store, actor(self.store, "PER-FARAH-DEMO"),
            self.store.q1("SELECT id FROM authority_profiles LIMIT 1")["id"],
            change_reason="Test isolation version (fictional)")["versions"][-1]["id"]
        self.reviewer = actor(self.store, ROHAN)
        self.officer = actor(self.store, MEERA)
        self.preparer = actor(self.store, ASHA)
        self.pid = project_id(self.store)

    # -- helpers ----------------------------------------------------------
    def instrument(self, **kw):
        kw.setdefault("issuer_ref", "MPCB-style issuer (fictional)")
        kw.setdefault("instrument_type", "CTO")
        kw.setdefault("source_ref", "Consent O-2 (fictional)")
        kw.setdefault("holder_org_id", EPC_ORG)
        kw.setdefault("parcel_ref", PARCEL)
        kw.setdefault("phase", "PHASE-1")
        kw.setdefault("point_ref", "P-2")
        kw.setdefault("stream_category", STREAM)
        kw.setdefault("jurisdiction", JURISDICTION)
        kw.setdefault("validity_mode", "fixed")
        kw.setdefault("printed_valid_from", "2026-01-01")
        kw.setdefault("printed_valid_to", "2027-12-31")
        return authority.record_instrument(self.store, self.officer,
                                          profile_version_id=self.version_id, **kw)

    def satisfy(self, inst, dimension="site", **kw):
        kw.setdefault("basis_ref", "Order text (fictional)")
        kw.setdefault("decision", "satisfied")
        kw.setdefault("phase", "PHASE-1")
        kw.setdefault("point_ref", "P-2")
        kw.setdefault("stream_category", STREAM)
        return authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"], obligation=dimension, **kw)

    def evaluate(self, **kw):
        kw.setdefault("stream_category", STREAM)
        return authority.evaluate(self.store, self.reviewer,
                                  profile_version_id=self.version_id, **kw)

    def codes(self, **kw):
        return {r["code"] for r in self.evaluate(**kw)["reasons"]}

    def dimension(self, name, **kw):
        return self.evaluate(**kw)["dimensions"][name]


class TestTheSixDimensions(InstrumentFixture):
    def test_a_fully_scoped_instrument_satisfies_its_dimension(self):
        inst = self.instrument()
        self.assertEqual(inst["scope"]["stated"],
                         {"jurisdiction": True, "holder_org_id": True,
                          "parcel_ref": True, "phase": True, "point_ref": True,
                          "stream_category": True})
        self.satisfy(inst)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_a_blank_jurisdiction_never_passes(self):
        inst = self.instrument(jurisdiction="")
        self.satisfy(inst)
        self.assertIn("JURISDICTION_UNSTATED", self.codes())
        self.assertNotEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_a_different_jurisdiction_is_a_mismatch(self):
        inst = self.instrument(jurisdiction="IN-GJ (fictional)")
        self.satisfy(inst)
        self.assertIn("JURISDICTION_MISMATCH", self.codes())

    def test_a_blank_holder_never_passes(self):
        inst = self.instrument(holder_org_id=None)
        self.satisfy(inst)
        self.assertIn("HOLDER_UNSTATED", self.codes())

    def test_a_different_holder_is_a_mismatch(self):
        inst = self.instrument(holder_org_id=DEV_ORG)
        self.satisfy(inst)
        self.assertIn("HOLDER_MISMATCH",
                      self.codes(jurisdiction=JURISDICTION, holder_org_id=EPC_ORG))

    def test_an_unresolvable_holder_is_refused_at_record_time(self):
        with self.assertRaises(ApiError) as caught:
            self.instrument(holder_org_id="ORG-GHOST-DEMO")
        self.assertEqual(caught.exception.code, "HOLDER_UNKNOWN")

    def test_a_blank_parcel_never_passes(self):
        inst = self.instrument(parcel_ref="")
        self.satisfy(inst)
        self.assertIn("PARCEL_UNSTATED", self.codes())

    def test_a_different_parcel_is_a_mismatch(self):
        inst = self.instrument(parcel_ref="PLOT-OTHER-1 (fictional)")
        self.satisfy(inst)
        self.assertIn("PARCEL_MISMATCH", self.codes(parcel_ref=PARCEL))

    def test_a_finding_for_another_phase_or_point_never_satisfies(self):
        inst = self.instrument()
        self.satisfy(inst, phase="PHASE-2")
        self.assertIn("PHASE_MISMATCH", self.codes())
        inst2 = self.instrument()
        self.satisfy(inst2, point_ref="P-9")
        self.assertIn("POINT_MISMATCH", self.codes())

    def test_an_instrument_scoped_to_another_stream_does_not_cover_this_one(self):
        inst = self.instrument(stream_category="DOMESTIC_SEWAGE")
        self.satisfy(inst)
        self.assertIn("STREAM_MISMATCH", self.codes())

    def test_a_blank_point_on_the_instrument_leaves_the_finding_to_narrow(self):
        inst = self.instrument(point_ref="")
        self.satisfy(inst)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")


class TestValidity(InstrumentFixture):
    def test_fixed_validity_inside_the_printed_window_passes(self):
        inst = self.instrument()
        self.satisfy(inst)
        self.assertEqual(inst["validity"]["reason"], "WITHIN_PRINTED_VALIDITY")
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_a_blank_expiry_never_passes_even_with_a_determination(self):
        inst = self.instrument(printed_valid_to=None)
        self.satisfy(inst)
        self.assertIn("BLANK_EXPIRY_NEVER_PASSES", self.codes())
        authority.record_scope_determination(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"], basis_ref="Determination DET-2 (fictional)",
            obligation="site", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM)
        result = self.evaluate()
        self.assertIn("BLANK_EXPIRY_NEVER_PASSES",
                      {r["code"] for r in result["reasons"]})
        self.assertEqual(result["dimensions"]["site"]["outcome"], "UNKNOWN")

    def test_an_expired_order_needs_a_documented_determination(self):
        inst = self.instrument(printed_valid_from="2019-01-01",
                               printed_valid_to="2020-12-31")
        self.satisfy(inst)
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", self.codes())
        self.assertEqual(self.dimension("site")["outcome"], "UNKNOWN")

    def test_a_generic_continuing_validity_rule_is_not_a_determination(self):
        inst = self.instrument(printed_valid_from="2019-01-01",
                               printed_valid_to="2020-12-31")
        self.satisfy(inst)
        authority.record_evidence_doc(
            self.store, self.reviewer, profile_version_id=self.version_id,
            kind="generic_continuing_validity_rule",
            source_ref="Generic rule (fictional)", verified=True)
        codes = self.codes()
        self.assertIn("GENERIC_RULE_NOT_A_SCOPE_DETERMINATION", codes)
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", codes)
        self.assertNotEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_a_documented_determination_cures_an_expired_order(self):
        inst = self.instrument(printed_valid_from="2019-01-01",
                               printed_valid_to="2020-12-31")
        self.satisfy(inst)
        finding = authority.record_scope_determination(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"],
            basis_ref="Determination DET-1: continuing validity confirmed for "
                      "PHASE-1 industrial stream (fictional)",
            obligation="site", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM)
        self.assertEqual(finding["basis_kind"], "documented_determination")
        self.assertNotIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", self.codes())
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")
        self.assertEqual(self.dimension("site")["mode"], "RECORDED_BASIS")

    def test_a_determination_without_a_document_is_refused(self):
        inst = self.instrument(validity_mode="continuing")
        with self.assertRaises(ApiError) as caught:
            authority.record_scope_determination(
                self.store, self.officer, profile_version_id=self.version_id,
                instrument_id=inst["id"], basis_ref="")
        self.assertEqual(caught.exception.code,
                         "DOCUMENTED_DETERMINATION_REQUIRES_BASIS")

    def test_continuing_validity_still_needs_its_own_basis(self):
        inst = self.instrument(validity_mode="continuing",
                               printed_valid_from=None, printed_valid_to=None)
        self.satisfy(inst)
        self.assertIn("CONTINUING_VALIDITY_DETERMINATION_REQUIRED", self.codes())
        authority.record_scope_determination(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"], basis_ref="Determination DET-3 (fictional)",
            obligation="site", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_an_unresolved_validity_mode_never_passes(self):
        inst = self.instrument(validity_mode="unknown")
        self.satisfy(inst)
        self.assertIn("VALIDITY_MODE_UNRESOLVED", self.codes())

    def test_a_backwards_printed_window_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.instrument(printed_valid_from="2027-01-01",
                            printed_valid_to="2026-01-01")
        self.assertEqual(caught.exception.code, "VALIDITY_WINDOW_INVALID")


class TestSupersession(InstrumentFixture):
    def successor(self, previous, **kw):
        return self.instrument(supersedes_id=previous["id"], **kw)

    def test_a_successor_names_what_it_replaces_and_the_predecessor_records_it(self):
        first = self.instrument(source_ref="Consent O-2 (fictional)")
        second = self.successor(first, source_ref="Consent O-2 revised (fictional)")
        self.assertEqual(second["supersedes_id"], first["id"])
        previous = authority.get_instrument(self.store, self.officer, first["id"])
        self.assertEqual(previous["instrument_status"], "superseded")
        self.assertEqual(previous["superseded_by"], second["id"])
        self.assertEqual(previous["validity"]["reason"], "INSTRUMENT_SUPERSEDED")

    def test_the_superseded_instrument_stops_satisfying_anything(self):
        first = self.instrument()
        self.satisfy(first)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")
        second = self.successor(first)
        self.satisfy(second, basis_ref="Revised order text (fictional)")
        outcome = self.evaluate()
        self.assertIn("INSTRUMENT_SUPERSEDED",
                      {r["code"] for r in outcome["reasons"]})
        self.assertEqual(outcome["dimensions"]["site"]["outcome"], "SATISFIED")
        self.assertEqual(outcome["dimensions"]["site"]["mode"], "RECORDED_BASIS")

    def test_only_the_issuing_authority_may_replace_its_own_instrument(self):
        first = self.instrument()
        with self.assertRaises(ApiError) as caught:
            self.successor(first, issuer_ref="Another issuer (fictional)")
        self.assertEqual(caught.exception.code, "SUPERSEDES_DIFFERENT_ISSUER")

    def test_an_unknown_predecessor_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.instrument(supersedes_id="INS-NOT-AN-INSTRUMENT")
        self.assertEqual(caught.exception.code, "SUPERSEDES_UNKNOWN_INSTRUMENT")

    def test_one_instrument_cannot_be_superseded_twice(self):
        first = self.instrument()
        self.successor(first)
        with self.assertRaises(ApiError) as caught:
            self.successor(first)
        self.assertEqual(caught.exception.code, "ALREADY_SUPERSEDED_INSTRUMENT")

    def test_the_chain_reads_both_ways(self):
        first = self.instrument()
        second = self.successor(first)
        third = self.successor(second)
        chain = authority.instrument_chain(self.store, self.officer, second["id"])
        self.assertEqual([p["id"] for p in chain["predecessors"]], [first["id"]])
        self.assertEqual([s["id"] for s in chain["successors"]], [third["id"]])
        self.assertEqual(chain["current"]["id"], second["id"])
        self.assertTrue(chain["linear"])


class TestCancellation(InstrumentFixture):
    def cancel(self, inst, **kw):
        kw.setdefault("basis_ref", "Cancellation letter C-9 (fictional)")
        return authority.cancel_instrument(self.store, self.officer, inst["id"], **kw)

    def test_a_cancelled_instrument_stops_satisfying(self):
        inst = self.instrument()
        self.satisfy(inst)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")
        cancelled = self.cancel(inst, reason="Issuer withdrew the order (fictional).")
        self.assertEqual(cancelled["instrument_status"], "cancelled")
        self.assertEqual(cancelled["cancellation"]["basis_ref"],
                         "Cancellation letter C-9 (fictional)")
        self.assertIn("INSTRUMENT_CANCELLED", self.codes())

    def test_cancellation_requires_a_basis(self):
        inst = self.instrument()
        with self.assertRaises(ApiError) as caught:
            self.cancel(inst, basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_cancellation_cannot_be_repeated(self):
        inst = self.instrument()
        self.cancel(inst)
        with self.assertRaises(ApiError) as caught:
            self.cancel(inst)
        self.assertEqual(caught.exception.code, "ALREADY_CANCELLED")

    def test_cancellation_beats_a_documented_determination(self):
        inst = self.instrument(printed_valid_from="2019-01-01",
                               printed_valid_to="2020-12-31")
        self.satisfy(inst)
        authority.record_scope_determination(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"], basis_ref="Determination DET-4 (fictional)",
            obligation="site", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM)
        self.cancel(inst)
        self.assertIn("INSTRUMENT_CANCELLED", self.codes())
        self.assertEqual(self.dimension("site")["outcome"], "UNKNOWN")

    def test_a_superseded_instrument_is_cancelled_through_its_successor(self):
        first = self.instrument()
        self.instrument(supersedes_id=first["id"])
        with self.assertRaises(ApiError) as caught:
            self.cancel(first)
        self.assertEqual(caught.exception.code, "CANNOT_CANCEL_SUPERSEDED")

    def test_a_cancelled_instrument_is_not_replaced_by_a_successor(self):
        inst = self.instrument()
        self.cancel(inst)
        with self.assertRaises(ApiError) as caught:
            self.instrument(supersedes_id=inst["id"])
        self.assertEqual(caught.exception.code, "CANNOT_SUPERSEDE_CANCELLED")

    def test_an_instrument_cannot_be_recorded_as_already_cancelled(self):
        with self.assertRaises(ApiError) as caught:
            self.instrument(instrument_status="cancelled")
        self.assertEqual(caught.exception.code, "INSTRUMENT_STATUS_NOT_SETTABLE")


class TestExemptions(InstrumentFixture):
    def test_an_exemption_satisfies_a_scoped_site_obligation(self):
        inst = self.instrument(instrument_type="EXEMPTION",
                               source_ref="Site exemption E-3 (fictional)")
        self.satisfy(inst)
        outcome = self.evaluate()
        self.assertEqual(outcome["dimensions"]["site"]["outcome"], "SATISFIED")
        self.assertEqual(outcome["dimensions"]["site"]["mode"], "EXEMPTION")

    def test_an_exemption_cannot_stand_in_for_a_network_obligation(self):
        inst = self.instrument(instrument_type="EXEMPTION")
        self.satisfy(inst, dimension="network")
        codes = self.codes()
        self.assertIn("EXEMPTION_DIMENSION_UNSUPPORTED", codes)
        self.assertEqual(self.dimension("network")["outcome"], "UNKNOWN")

    def test_an_exemption_is_still_an_instrument_with_a_scope_and_a_date(self):
        inst = self.instrument(instrument_type="EXEMPTION", jurisdiction="")
        self.satisfy(inst)
        self.assertIn("JURISDICTION_UNSTATED", self.codes())
        self.assertTrue(inst["is_exemption"])

    def test_an_exemption_never_outranks_a_prohibition(self):
        inst = self.instrument(instrument_type="EXEMPTION")
        self.satisfy(inst)
        authority.record_finding(
            self.store, self.officer, profile_version_id=self.version_id,
            decision="prohibited", obligation="site", phase="PHASE-1",
            point_ref="P-2", stream_category=STREAM,
            basis_ref="Verified prohibition (fictional)")
        outcome = self.evaluate()
        self.assertEqual(outcome["status"], "HELD")
        self.assertEqual(outcome["dimensions"]["site"]["outcome"], "PROHIBITED")


class TestUnresolvedTransition(InstrumentFixture):
    def transition(self, **kw):
        kw.setdefault("printed_valid_from", "2021-01-01")
        kw.setdefault("printed_valid_to", "2021-12-31")
        kw.setdefault("transition_state", "renewal_pending")
        kw.setdefault("transition_ref", "RENEWAL-O-2 (fictional)")
        return self.instrument(**kw)

    def test_a_pending_renewal_is_an_unresolved_transition_not_an_expiry(self):
        inst = self.transition()
        self.satisfy(inst)
        codes = self.codes()
        self.assertIn("UNRESOLVED_TRANSITION", codes)
        self.assertNotIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", codes)

    def test_a_transition_needs_its_reference(self):
        with self.assertRaises(ApiError) as caught:
            self.transition(transition_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_determination_must_name_the_transition_it_resolves(self):
        inst = self.transition()
        with self.assertRaises(ApiError) as caught:
            authority.record_scope_determination(
                self.store, self.officer, profile_version_id=self.version_id,
                instrument_id=inst["id"], basis_ref="Determination DET-5 (fictional)",
                obligation="site", phase="PHASE-1", point_ref="P-2",
                stream_category=STREAM, transition_ref="RENEWAL-OTHER (fictional)")
        self.assertEqual(caught.exception.code, "TRANSITION_REF_MISMATCH")

    def test_a_determination_naming_the_transition_resolves_it(self):
        inst = self.transition()
        self.satisfy(inst)
        authority.record_scope_determination(
            self.store, self.officer, profile_version_id=self.version_id,
            instrument_id=inst["id"],
            basis_ref="Determination DET-6: renewal pending, transition period "
                      "applies (fictional)",
            obligation="site", phase="PHASE-1", point_ref="P-2",
            stream_category=STREAM, transition_ref="RENEWAL-O-2 (fictional)")
        codes = self.codes()
        self.assertNotIn("UNRESOLVED_TRANSITION", codes)
        self.assertEqual(self.dimension("site")["outcome"], "SATISFIED")

    def test_an_unknown_transition_state_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.transition(transition_state="waiting")
        self.assertEqual(caught.exception.status, 422)
        self.assertIn("transition_state", caught.exception.message)


class TestTheFixtureAndTheReader(InstrumentFixture):
    """A14's own test: the seeded pilot must show the expired-looking historical
    order and the generic continuing-validity rule, and neither may pass."""

    def test_the_seeded_pilot_has_the_historical_order_and_the_generic_rule(self):
        snapshot = authority.instrument_snapshot(self.store, self.reviewer,
                                                 self.seeded_version_id,
                                                 stream_category=STREAM)
        states = {i["validity"]["reason"]: i for i in snapshot["instruments"]}
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", states)
        expired = states["EXPIRED_SCOPE_DETERMINATION_REQUIRED"]
        self.assertEqual(expired["printed_valid_from"], "2019-01-01")
        self.assertEqual(expired["printed_valid_to"], "2020-12-31")
        self.assertEqual(snapshot["state"], "DETERMINATION_REQUIRED")
        self.assertIn(expired["instrument_id"],
                      snapshot["awaiting_determination"])
        docs = [dict(r) for r in self.store.q(
            "SELECT kind FROM evidence_docs WHERE profile_version_id=?",
            (self.seeded_version_id,))]
        self.assertIn("generic_continuing_validity_rule",
                      {d["kind"] for d in docs})

    def test_the_seeded_pilot_shows_a_transition_and_a_cancelled_exemption(self):
        snapshot = authority.instrument_snapshot(self.store, self.reviewer,
                                                 self.seeded_version_id,
                                                 stream_category=STREAM)
        states = {i["validity"]["reason"] for i in snapshot["instruments"]}
        self.assertIn("UNRESOLVED_TRANSITION", states)
        self.assertIn("INSTRUMENT_CANCELLED", states)
        self.assertIn("STREAM_MISMATCH",
                      {code for i in snapshot["instruments"]
                       for code in i["scope_reasons"]})

    def test_an_instrument_recorded_as_superseded_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            self.instrument(instrument_status="superseded")
        self.assertEqual(caught.exception.code, "INSTRUMENT_STATUS_NOT_SETTABLE")

    def test_listing_is_by_profile_version(self):
        listed = authority.list_instruments(self.store, self.reviewer,
                                            self.seeded_version_id)
        self.assertGreaterEqual(len(listed), 4)
        self.assertTrue(all(item["instrument_status"] for item in listed))


class TestTheCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "pilot.db")

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "app.authority", *args, "--db", self.db],
            capture_output=True, text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def test_the_instruments_command_reports_the_expired_order_and_exits_3(self):
        first = self.run_cli("instruments")
        self.assertEqual(first.returncode, 3, first.stderr)
        self.assertIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED", first.stdout)
        self.assertIn("DETERMINATION_REQUIRED", first.stdout)
        self.assertIn("IN-MH (fictional)", first.stdout)

    def test_the_scope_command_reports_the_dimensions_and_the_meaning(self):
        out = self.run_cli("scope")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("REVIEW_REQUIRED", out.stdout)
        self.assertIn("not a discharge permission", out.stdout)
        self.assertIn("GENERIC_RULE_NOT_A_SCOPE_DETERMINATION", out.stdout)

    def test_determine_then_scope_clears_the_site_dimension(self):
        before = self.run_cli("scope", "--json")
        self.assertEqual(before.returncode, 3, before.stderr)
        document = json.loads(before.stdout)
        site = [r for r in document["reasons"]
                if r["code"] == "EXPIRED_SCOPE_DETERMINATION_REQUIRED"]
        self.assertTrue(site)
        target = site[0]["source"]
        determined = self.run_cli(
            "determine", target, "--basis-ref",
            "Determination DET-CLI: continuing validity confirmed (fictional)")
        self.assertEqual(determined.returncode, 0, determined.stderr)
        after = json.loads(self.run_cli("scope", "--json").stdout)
        self.assertNotIn("EXPIRED_SCOPE_DETERMINATION_REQUIRED",
                         {r["code"] for r in after["reasons"]})

    def test_determine_without_a_basis_is_refused(self):
        out = self.run_cli("determine", "INS-NOT-AN-INSTRUMENT")
        self.assertEqual(out.returncode, 2)
        self.assertIn("REFUSED", out.stderr)


if __name__ == "__main__":
    unittest.main()
