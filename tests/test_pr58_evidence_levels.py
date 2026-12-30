"""PR-58: evidence levels as a machine-readable scale (Delivery Plan §01, Gap 4).

The §01 review left two gaps. PR-57 closed "a change of plan is still an outcome";
this closes "evidence levels as a machine-readable scale instead of prose". The tests
hold four things:

* **the scale exists and is honest** — five rungs, each saying what it asserts and what
  it explicitly does not, with no rung claiming accuracy, admissibility or weight;
* **a level is derived, never declared** — every rung is read from a fact the product
  already records (scan, review, attestation, verified signature), with the person and
  the moment from the audit journal, and no route on the surface can set one;
* **the rungs are a set, not a score** — a hole beneath the top rung cannot be bought
  past by "at least E2", and superseding an accepted version does not un-happen the
  acceptance: the check happened, `current_use` is what changes;
* **a level is load-bearing** — a PR-11 policy rule may require a minimum rung, and the
  mandatory-evidence test then reports `EVIDENCE_BELOW_REQUIRED_LEVEL` with the level it
  saw, the level it needed and the action that would establish the next rung.
"""
from __future__ import annotations

import unittest

from app import cases, evidence, evidence_levels, native_evidence, policies
from app.errors import ApiError
from app.seed import ASHA, FARAH, MEERA, ROHAN
from tests.support import actor, project_id, seeded_store
from tests.test_policies import rule
from tests.test_http_api import HttpFixture


class LevelFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.preparer = actor(self.store, ASHA)    # records documents
        self.verifier = actor(self.store, FARAH)   # independent scope verifier
        self.officer = actor(self.store, MEERA)    # clears and accepts
        self.reviewer = actor(self.store, ROHAN)
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]

    def laboratory(self, **kw):
        body = dict(name="Konkan Analytical (fictional)",
                    accreditation_ref="NABL-ACC-77 (fictional)",
                    recognised_from="2026-01-01", recognised_to="2027-12-31",
                    scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
        body.update(kw)
        return evidence.record_laboratory(self.store, self.preparer, **body)

    def certificate(self, lab, **kw):
        body = dict(certificate_number="CERT-A58 (fictional)",
                    valid_from="2026-01-01", valid_to="2026-12-31",
                    laboratory_id=lab["id"],
                    accreditation_ref=lab["accreditation_ref"],
                    scopes=[{"matrix": "DRINKING_WATER", "parameter": "pH"}])
        body.update(kw)
        return evidence.record_lab_certificate(self.store, self.preparer, **body)

    def report(self, **kw):
        body = dict(issuer="Konkan Analytical (fictional)",
                    report_id="RPT-A58 (fictional)",
                    issue_time="2026-10-09T10:00:00+05:30",
                    sampled_at="2026-10-07T16:40:00+05:30",
                    method="APHA 4500-H", result_text="pH 7.1", unit="pH units",
                    raw_content=b"A58 report bytes (fictional)",
                    batch_revision_id=self.rev)
        body.update(kw)
        return evidence.record_evidence_file(self.store, self.preparer, **body)

    def cleared(self, evidence_id):
        return evidence.set_scan_status(self.store, self.officer, evidence_id,
                                        "cleared")

    def accepted(self, evidence_id):
        self.cleared(evidence_id)
        return evidence.set_review_status(self.store, self.officer, evidence_id,
                                          "accepted")

    def attested(self, evidence_id, certificate_id, matrix="DRINKING_WATER",
                 parameter="pH", **kw):
        return evidence.attest_evidence(
            self.store, self.verifier, evidence_id=evidence_id,
            certificate_id=certificate_id, matrix_reported=matrix,
            parameter=parameter, **kw)

    def signed(self, evidence_id, *, verify=True, link=True):
        art = native_evidence.register_signed_artefact(
            self.store, self.preparer,
            artefact_kind="NATIVE_SIGNED_DOCUMENT",
            issuer_org_id="ORG-ISSUER-DEMO", issuer_ref="ISS-A58 (fictional)",
            raw_content=b"signed bytes (fictional)",
            evidence_file_id=evidence_id if link else None,
            batch_revision_id=self.rev)
        if verify:
            native_evidence.verify_signed_artefact(self.store, self.officer,
                                                   art["id"])
        return art

    def full(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        self.signed(report["id"])
        return report, cert

    def level(self, evidence_id):
        return evidence_levels.level_for(self.store, self.officer, evidence_id)


class TestScale(LevelFixture):
    def test_the_scale_has_five_ordered_rungs(self):
        out = evidence_levels.scale()
        names = [rung["level"] for rung in out["levels"]]
        self.assertEqual(names, ["E0_HELD", "E1_CLEARED", "E2_FIELDS_VERIFIED",
                                 "E3_ISSUER_SCOPE_VERIFIED",
                                 "E4_EXTERNALLY_SIGNED"])
        self.assertEqual([r["rank"] for r in out["levels"]], [0, 1, 2, 3, 4])

    def test_every_rung_says_what_it_asserts_and_what_it_does_not(self):
        for rung in evidence_levels.scale()["levels"]:
            self.assertTrue(rung["asserts"].strip(), rung["level"])
            self.assertTrue(rung["does_not_assert"].strip(), rung["level"])
            self.assertTrue(rung["established_by"].strip(), rung["level"])

    def test_no_rung_claims_admissibility_or_weight(self):
        out = evidence_levels.scale()
        self.assertIn("admissible", out["rule"])
        for rung in out["levels"]:
            self.assertNotIn("admissible", rung["asserts"].lower())
            self.assertNotIn("weight", rung["asserts"].lower())
        self.assertIn("No rung asserts accuracy, admissibility or weight",
                      " ".join(out["notes"]))

    def test_every_rung_is_established_by_a_recorded_fact_not_a_declaration(self):
        # Nothing on the scale is a free-text grade: each rung names the stored fact
        # (and, for the three that involve a person, the journal event).
        rungs = {r["level"]: r for r in evidence_levels.scale()["levels"]}
        self.assertEqual(rungs["E1_CLEARED"]["established_by"],
                         "evidence_files.scan_status = 'cleared'")
        self.assertEqual(rungs["E2_FIELDS_VERIFIED"]["established_by"],
                         "evidence_files.review_status = 'accepted'")
        self.assertEqual(rungs["E3_ISSUER_SCOPE_VERIFIED"]["established_by"],
                         "evidence_attestations.status = 'in_scope'")
        self.assertEqual(rungs["E4_EXTERNALLY_SIGNED"]["established_by"],
                         "signed_artefacts.validation_status = 'verified'")

    def test_level_names_are_normalised_and_numbers_are_refused(self):
        self.assertEqual(evidence_levels.normalise_level("e2_fields_verified"),
                         "E2_FIELDS_VERIFIED")
        self.assertEqual(evidence_levels.normalise_level("2"), "E2_FIELDS_VERIFIED")
        for bad in ("E9_NOPE", "strong", ""):
            if not bad:
                continue
            with self.assertRaises(ApiError) as caught:
                evidence_levels.normalise_level(bad)
            self.assertEqual(caught.exception.code, "EVIDENCE_LEVEL_UNKNOWN")
            self.assertEqual(caught.exception.extra["allowed"],
                             list(evidence_levels.LEVELS))

    def test_a_numeric_rank_is_refused_rather_than_guessed(self):
        with self.assertRaises(ApiError) as caught:
            evidence_levels.normalise_level(3)
        self.assertEqual(caught.exception.code, "EVIDENCE_LEVEL_UNKNOWN")

    def test_meets_is_cumulative_so_a_high_rung_cannot_fill_a_hole(self):
        holed = ["E0_HELD", "E1_CLEARED", "E4_EXTERNALLY_SIGNED"]
        out = evidence_levels.meets(holed, "E2_FIELDS_VERIFIED")
        self.assertFalse(out["satisfied"])
        self.assertEqual(out["missing"], ["E2_FIELDS_VERIFIED"])
        self.assertEqual(out["next_action"], "VERIFY_THE_FIELDS")
        good = evidence_levels.meets(["E0_HELD", "E1_CLEARED",
                                      "E2_FIELDS_VERIFIED"], "E2_FIELDS_VERIFIED")
        self.assertTrue(good["satisfied"])
        self.assertEqual(good["missing"], [])

    def test_no_minimum_is_satisfied_by_construction(self):
        out = evidence_levels.meets([], "")
        self.assertTrue(out["satisfied"])
        self.assertEqual(out["required"], "")


class TestRungsAreDerived(LevelFixture):
    def test_a_new_file_is_only_held(self):
        report = self.report()
        out = self.level(report["id"])
        self.assertEqual(out["level"], "E0_HELD")
        self.assertEqual(out["rungs"], ["E0_HELD"])
        self.assertEqual(out["next_action"], "CLEAR_THE_SCAN")
        self.assertFalse(out["usable_by_rules"])
        self.assertIn("quarantined", " ".join(out["why_not_usable"]))

    def test_cleared_names_the_person_and_the_moment_from_the_journal(self):
        report = self.report()
        self.cleared(report["id"])
        out = self.level(report["id"])
        self.assertEqual(out["rungs"], ["E0_HELD", "E1_CLEARED"])
        by = out["established"]["E1_CLEARED"]["by"]
        self.assertEqual(by["person_id"], self.officer.person_id)
        self.assertTrue(by["at"])
        # Cleared but not accepted: a rule still cannot rely on it.
        self.assertFalse(out["usable_by_rules"])
        self.assertIn("no person has accepted its fields",
                      " ".join(out["why_not_usable"]))

    def test_accepted_fields_make_the_file_usable_and_keep_the_reason(self):
        report = self.report()
        self.accepted(report["id"])
        out = self.level(report["id"])
        self.assertEqual(out["level"], "E2_FIELDS_VERIFIED")
        self.assertTrue(out["usable_by_rules"])
        by = out["established"]["E2_FIELDS_VERIFIED"]["by"]
        self.assertEqual(by["person_id"], self.officer.person_id)
        self.assertTrue(by["at"])

    def test_an_in_scope_attestation_is_the_third_rung_and_names_the_certificate(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        out = self.level(report["id"])
        self.assertEqual(out["level"], "E3_ISSUER_SCOPE_VERIFIED")
        by = out["established"]["E3_ISSUER_SCOPE_VERIFIED"]["by"]
        self.assertEqual(by["certificate_id"], cert["id"])
        self.assertEqual(by["person_id"], self.verifier.person_id)
        self.assertEqual(by["matrix_reported"], "DRINKING_WATER")

    def test_an_out_of_scope_attestation_lowers_nothing_and_leaves_no_rung(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        out = self.attested(report["id"], cert["id"], matrix="WASTEWATER")
        self.assertEqual(out["status"], "out_of_scope")
        level = self.level(report["id"])
        self.assertNotIn("E3_ISSUER_SCOPE_VERIFIED", level["rungs"])
        self.assertEqual(level["level"], "E2_FIELDS_VERIFIED")
        # The report is still held, still cleared, still field-verified.
        self.assertIn("E0_HELD", level["rungs"])
        self.assertTrue(level["usable_by_rules"])
        self.assertEqual(level["next_action"], "VERIFY_THE_ISSUER_SCOPE")

    def test_a_lapsed_recognition_cannot_establish_the_scope_rung(self):
        lab = self.laboratory(recognised_to="2026-06-30")
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        out = self.attested(report["id"], cert["id"], require_recognition=True)
        self.assertNotEqual(out["status"], "in_scope")
        self.assertNotIn("E3_ISSUER_SCOPE_VERIFIED", self.level(report["id"])["rungs"])

    def test_a_verified_signed_artefact_is_the_fourth_rung(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        art = self.signed(report["id"])
        out = self.level(report["id"])
        self.assertEqual(out["level"], "E4_EXTERNALLY_SIGNED")
        by = out["established"]["E4_EXTERNALLY_SIGNED"]["by"]
        self.assertEqual(by["signed_artefact_id"], art["id"])
        self.assertEqual(by["person_id"], self.officer.person_id)
        self.assertEqual(out["holes"], [])

    def test_an_unverified_signature_establishes_nothing(self):
        report = self.report()
        self.accepted(report["id"])
        self.signed(report["id"], verify=False)
        out = self.level(report["id"])
        self.assertNotIn("E4_EXTERNALLY_SIGNED", out["rungs"])
        # Scope comes before signature on the rungs that are still open.
        self.assertEqual(out["next_rung"], "E3_ISSUER_SCOPE_VERIFIED")
        self.assertEqual(out["next_action"], "VERIFY_THE_ISSUER_SCOPE")
        # The artefact exists on the case and is listed with its status, so the
        # absence of the rung is explained rather than mysterious.
        self.assertEqual(len(out["signed_artefacts"]), 1)
        self.assertFalse(out["signed_artefacts"][0]["counts_for_this_file"])

    def test_the_signature_rung_is_what_comes_next_once_scope_is_verified(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        self.signed(report["id"], verify=False)
        out = self.level(report["id"])
        self.assertEqual(out["next_rung"], "E4_EXTERNALLY_SIGNED")
        self.assertEqual(out["next_action"], "VERIFY_THE_SIGNED_ARTEFACT")

    def test_the_recorder_cannot_verify_their_own_signature(self):
        report = self.report()
        self.accepted(report["id"])
        art = self.signed(report["id"], verify=False)
        with self.assertRaises(ApiError) as caught:
            native_evidence.verify_signed_artefact(self.store, self.preparer,
                                                  art["id"])
        self.assertIn(caught.exception.code, {"VERIFIER_MUST_DIFFER",
                                              "OUT_OF_SCOPE"})
        self.assertNotIn("E4_EXTERNALLY_SIGNED", self.level(report["id"])["rungs"])

    def test_a_hole_beneath_the_top_rung_is_reported_not_hidden(self):
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        # Accepted and attested, but never cleared: the scan step was skipped.
        evidence.set_review_status(self.store, self.officer, report["id"], "accepted")
        self.attested(report["id"], cert["id"])
        out = self.level(report["id"])
        self.assertEqual(out["rungs"], ["E0_HELD", "E2_FIELDS_VERIFIED",
                                        "E3_ISSUER_SCOPE_VERIFIED"])
        self.assertEqual(out["holes"], ["E1_CLEARED"])
        self.assertEqual(out["next_action"], "CLEAR_THE_SCAN")
        self.assertFalse(out["usable_by_rules"])


class TestCurrencyIsNotARung(LevelFixture):
    def test_superseded_keeps_every_rung_and_names_the_successor(self):
        report, _ = self.full()
        successor = evidence.record_evidence_file(
            self.store, self.preparer, issuer="Konkan Analytical (fictional)",
            report_id="RPT-A58 (fictional)", raw_content=b"corrected bytes",
            batch_revision_id=self.rev, supersedes_id=report["id"])
        out = self.level(report["id"])
        self.assertEqual(out["current_use"], "SUPERSEDED")
        self.assertEqual(out["superseded_by_evidence_id"], successor["id"])
        # Superseding moves review_status; the checks that happened still happened.
        self.assertEqual(out["rungs"], ["E0_HELD", "E1_CLEARED",
                                        "E2_FIELDS_VERIFIED",
                                        "E3_ISSUER_SCOPE_VERIFIED",
                                        "E4_EXTERNALLY_SIGNED"])
        self.assertFalse(out["usable_by_rules"])
        self.assertIn("superseded", " ".join(out["why_not_usable"]))

    def test_a_rejected_version_is_not_usable_and_reaches_no_field_rung(self):
        report = self.report()
        self.cleared(report["id"])
        evidence.set_review_status(self.store, self.officer, report["id"], "rejected")
        out = self.level(report["id"])
        self.assertEqual(out["current_use"], "REJECTED")
        self.assertEqual(out["rungs"], ["E0_HELD", "E1_CLEARED"])
        self.assertFalse(out["usable_by_rules"])
        self.assertIn("rejected", " ".join(out["why_not_usable"]))

    def test_an_accepted_version_cannot_be_rejected_afterwards(self):
        # The product does not allow an acceptance to be overturned in place: this is
        # why supersession, not rejection, is what moves an accepted report out of use.
        report = self.report()
        self.accepted(report["id"])
        with self.assertRaises(ApiError) as caught:
            evidence.set_review_status(self.store, self.officer, report["id"],
                                       "rejected")
        self.assertEqual(caught.exception.status, 422)

    def test_an_open_deficiency_is_reported_beside_the_level(self):
        report = self.report()
        self.accepted(report["id"])
        evidence.record_deficiency(
            self.store, self.verifier, subject_type="evidence",
            subject_id=report["id"], code="ISSUER_UNVERIFIED",
            reason="Issuer letterhead questioned (fictional).")
        out = self.level(report["id"])
        self.assertTrue(out["disputed"])
        self.assertEqual([d["code"] for d in out["deficiencies"]],
                         ["ISSUER_UNVERIFIED"])
        self.assertIn("E2_FIELDS_VERIFIED", out["rungs"])
        self.assertFalse(out["usable_by_rules"])

    def test_a_resolved_deficiency_stops_disputing_without_being_deleted(self):
        report = self.report()
        self.accepted(report["id"])
        deficiency = evidence.record_deficiency(
            self.store, self.verifier, subject_type="evidence",
            subject_id=report["id"], code="ATTACHMENT_ILLEGIBLE",
            reason="Illegible attachment (fictional).")
        evidence.resolve_deficiency(self.store, self.officer, deficiency["id"],
                                    resolved_by_reference="Re-uploaded (fictional).")
        out = self.level(report["id"])
        self.assertFalse(out["disputed"])
        self.assertTrue(out["usable_by_rules"])
        rows = self.store.q("SELECT * FROM evidence_deficiencies WHERE id=?",
                            (deficiency["id"],))
        self.assertEqual(len(rows), 1)   # preserved, not deleted

    def test_the_projection_never_claims_to_decide_anything(self):
        report = self.report()
        out = self.level(report["id"])
        self.assertFalse(out["changes_status"])
        self.assertFalse(out["decides"])
        self.assertIn("admissible", out["rule"])


class TestLadder(LevelFixture):
    def test_the_ladder_counts_what_reaches_each_rung(self):
        strong, _ = self.full()
        weak = evidence.record_evidence_file(
            self.store, self.preparer, issuer="Other Lab (fictional)",
            report_id="RPT-WEAK (fictional)", raw_content=b"weak bytes",
            batch_revision_id=self.rev)
        out = evidence_levels.ladder(self.store, self.officer, self.batch["id"])
        self.assertEqual(out["count"], 2)
        self.assertEqual(out["by_level"]["E4_EXTERNALLY_SIGNED"], 1)
        self.assertEqual(out["by_level"]["E0_HELD"], 1)
        self.assertEqual(out["reached"]["E2_FIELDS_VERIFIED"], 1)
        self.assertEqual(out["unrecorded"]["not_cleared"], 1)
        self.assertEqual(out["unrecorded"]["fields_unverified"], 1)
        self.assertEqual(out["usable_by_rules"], [strong["id"]])
        self.assertIn(weak["id"], [item["evidence_id"] for item in out["evidence"]])

    def test_a_case_with_no_evidence_is_zero_not_missing(self):
        out = evidence_levels.ladder(self.store, self.officer, self.batch["id"])
        self.assertEqual(out["count"], 0)
        self.assertEqual(set(out["by_level"].values()), {0})
        self.assertEqual(out["unrecorded"]["not_cleared"], 0)

    def test_the_ladder_honours_an_explicit_revision(self):
        self.full()
        second = cases.add_revision(self.store, self.preparer,
                                    batch_id=self.batch["id"],
                                    change_reason="Quantity corrected (fictional).",
                                    source="revised sheet (fictional)")
        out = evidence_levels.ladder(self.store, self.officer, self.batch["id"],
                                     revision_id=second["id"])
        self.assertEqual(out["revision_id"], second["id"])
        self.assertEqual(out["count"], 0)

    def test_an_unknown_revision_is_concealed(self):
        with self.assertRaises(ApiError) as caught:
            evidence_levels.ladder(self.store, self.officer, self.batch["id"],
                                   revision_id="REV-NOPE")
        self.assertEqual(caught.exception.status, 404)

    def test_a_person_outside_the_project_cannot_read_the_ladder(self):
        outsider = type(self.officer)(
            person_id="PER-NOBODY", display_name="Nobody (fictional)",
            email="nobody@example", acting_org_id="ORG-NOPE", roles=set(),
            mfa_verified=True, session_id="test")
        with self.assertRaises(ApiError) as caught:
            evidence_levels.ladder(self.store, outsider, self.batch["id"])
        self.assertEqual(caught.exception.status, 404)


class TestLevelIsLoadBearing(LevelFixture):
    def _policy(self, minimum, key="TEST-LV58", code="EV"):
        pol = policies.create_policy_version(
            self.store, self.officer, policy_key=key,
            jurisdiction="IN-MH (fictional)", instrument_ref="Test (fictional)",
            rules=[rule(code, "EVIDENCE_MANDATORY",
                        params={"required_matrix": "DRINKING_WATER",
                                "parameter": "pH",
                                "min_evidence_level": minimum})])
        policies.submit_for_approval(self.store, self.officer, pol["id"])
        policies.approve_policy(self.store, self.reviewer, pol["id"])
        return pol

    def _run(self, key="TEST-LV58", code="EV"):
        run = policies.run_checks(self.store, self.preparer, revision_id=self.rev,
                                  stage="SUBMISSION", checklist="contractor",
                                  policy_key=key)
        return [r for r in run["results"] if r["rule_code"] == code][0]

    def test_the_mandatory_test_reports_the_level_it_saw(self):
        report = self.report()
        self.accepted(report["id"])
        out = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER", parameter="pH",
            minimum_level="E2_FIELDS_VERIFIED")
        self.assertTrue(out["evidence_level"]["satisfied"])
        self.assertEqual(out["evidence_level"]["level"], "E2_FIELDS_VERIFIED")
        self.assertNotIn("EVIDENCE_BELOW_REQUIRED_LEVEL",
                         [b["code"] for b in out["blockers"]])

    def test_below_the_required_level_names_both_levels_and_the_next_action(self):
        report = self.report()
        out = evidence.mandatory_evidence_test(
            self.store, self.officer, report["id"],
            required_matrix="DRINKING_WATER", parameter="pH",
            minimum_level="E2_FIELDS_VERIFIED")
        codes = [b["code"] for b in out["blockers"]]
        self.assertIn("EVIDENCE_BELOW_REQUIRED_LEVEL", codes)
        blocker = [b for b in out["blockers"]
                   if b["code"] == "EVIDENCE_BELOW_REQUIRED_LEVEL"][0]
        self.assertEqual(blocker["required_level"], "E2_FIELDS_VERIFIED")
        self.assertEqual(blocker["evidence_level"], "E0_HELD")
        self.assertEqual(blocker["missing_rungs"],
                         ["E1_CLEARED", "E2_FIELDS_VERIFIED"])
        self.assertEqual(blocker["next_action"], "CLEAR_THE_SCAN")
        self.assertFalse(out["satisfied"])

    def test_an_unknown_required_level_is_refused_not_ignored(self):
        report = self.report()
        with self.assertRaises(ApiError) as caught:
            evidence.mandatory_evidence_test(
                self.store, self.officer, report["id"],
                required_matrix="DRINKING_WATER", minimum_level="E9_NOPE")
        self.assertEqual(caught.exception.code, "EVIDENCE_LEVEL_UNKNOWN")

    def test_a_policy_rule_that_requires_a_rung_fails_with_the_level_named(self):
        self._policy("E2_FIELDS_VERIFIED")
        self.report()
        result = self._run()
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["actual"]["required_level"], "E2_FIELDS_VERIFIED")
        self.assertEqual(result["actual"]["evidence_level"], "E0_HELD")
        self.assertIn("CLEAR_THE_SCAN", result["rationale"])

    def test_the_rule_passes_the_rung_once_the_fact_is_recorded(self):
        self._policy("E2_FIELDS_VERIFIED")
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        result = self._run()
        self.assertEqual(result["outcome"], "satisfied", result)
        self.assertEqual(result["actual"]["evidence_level"], "E3_ISSUER_SCOPE_VERIFIED")

    def test_a_superseded_version_still_fails_even_at_the_required_level(self):
        self._policy("E2_FIELDS_VERIFIED")
        lab = self.laboratory()
        cert = self.certificate(lab)
        report = self.report()
        self.accepted(report["id"])
        self.attested(report["id"], cert["id"])
        evidence.record_evidence_file(
            self.store, self.preparer, issuer="Konkan Analytical (fictional)",
            report_id="RPT-A58 (fictional)", raw_content=b"corrected bytes",
            batch_revision_id=self.rev, supersedes_id=report["id"])
        result = self._run()
        self.assertNotEqual(result["outcome"], "satisfied")

    def test_a_level_on_a_non_evidence_evaluator_is_refused(self):
        with self.assertRaises(ApiError) as caught:
            policies.create_policy_version(
                self.store, self.officer, policy_key="TEST-LV58-WRONG",
                jurisdiction="IN-MH (fictional)",
                instrument_ref="Test (fictional)",
                rules=[rule("QTY", "QUANTITY_PRESENT",
                            params={"min_evidence_level": "E2_FIELDS_VERIFIED"})])
        self.assertEqual(caught.exception.code, "POLICY_PARAMS_INVALID")

    def test_a_level_off_the_scale_cannot_be_drafted_into_a_rule(self):
        with self.assertRaises(ApiError) as caught:
            policies.create_policy_version(
                self.store, self.officer, policy_key="TEST-LV58-BAD",
                jurisdiction="IN-MH (fictional)",
                instrument_ref="Test (fictional)",
                rules=[rule("EV", "EVIDENCE_MANDATORY",
                            params={"required_matrix": "DRINKING_WATER",
                                    "min_evidence_level": "reasonably strong"})])
        self.assertEqual(caught.exception.code, "POLICY_PARAMS_INVALID")

    def test_a_drafted_level_is_visible_on_the_policy_version(self):
        pol = self._policy("E3_ISSUER_SCOPE_VERIFIED")
        stored = policies.get_policy(self.store, self.officer, pol["id"])
        self.assertEqual(stored["rules"][0]["params"]["min_evidence_level"],
                         "E3_ISSUER_SCOPE_VERIFIED")


class TestHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.preparer = actor(self.store, ASHA)
        self.officer = actor(self.store, MEERA)
        self.verifier = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.batch = cases.create_batch(
            self.store, self.preparer, project_id=self.pid,
            opening_litres_raw="12 kL", opening_state="measured")
        self.rev = self.batch["revisions"][0]["id"]
        self.token = self.dev_token(MEERA, "ORG-UTIL-DEMO")

    def _report(self, **kw):
        payload = dict(issuer="Konkan Analytical (fictional)",
                       report_id="RPT-HTTP58 (fictional)",
                       raw_content=b"HTTP58 bytes", batch_revision_id=self.rev)
        payload.update(kw)
        return evidence.record_evidence_file(self.store, self.preparer, **payload)

    def test_release_marker(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, "pr-62"))

    def test_the_scale_is_readable_over_http(self):
        status, body = self.call("GET", "/v1/evidence-levels/scale",
                                 token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["levels"]), 5)
        self.assertEqual(body["levels"][0]["level"], "E0_HELD")

    def test_one_artefacts_level_over_http(self):
        report = self._report()
        status, body = self.call(
            "GET", f"/v1/evidence-files/{report['id']}/level", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["level"], "E0_HELD")
        self.assertFalse(body["usable_by_rules"])

    def test_the_case_ladder_over_http(self):
        self._report()
        status, body = self.call(
            "GET", f"/v1/batches/{self.batch['id']}/evidence-levels",
            token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["by_level"]["E0_HELD"], 1)

    def test_the_ladder_takes_a_revision_selector(self):
        self._report()
        status, body = self.call(
            "GET", f"/v1/batches/{self.batch['id']}/evidence-levels"
                   f"?revision_id={self.rev}", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["revision_id"], self.rev)

    def test_an_unknown_file_is_concealed(self):
        status, body = self.call("GET", "/v1/evidence-files/EVD-NOPE/level",
                                 token=self.token)
        self.assertEqual(status, 404, body)
        self.assertEqual(body["code"], "NOT_FOUND")

    def test_the_levels_are_read_only_over_http(self):
        report = self._report()
        status, body = self.call(
            "POST", f"/v1/evidence-files/{report['id']}/level", {},
            token=self.token)
        self.assertIn(status, {404, 405}, body)

    def test_the_surface_needs_a_session(self):
        status, body = self.call("GET", "/v1/evidence-levels/scale")
        self.assertEqual(status, 401, body)

    def test_the_mandatory_test_route_accepts_a_minimum(self):
        report = self._report()
        status, body = self.call(
            "GET", f"/v1/evidence-files/{report['id']}/mandatory-test"
                   f"?required_matrix=DRINKING_WATER&minimum_level=E2_FIELDS_VERIFIED",
            token=self.token)
        self.assertEqual(status, 200, body)
        self.assertFalse(body["satisfied"])
        self.assertIn("EVIDENCE_BELOW_REQUIRED_LEVEL",
                      [b["code"] for b in body["blockers"]])
        self.assertEqual(body["evidence_level"]["required_level"],
                         "E2_FIELDS_VERIFIED")

    def test_the_register_listing_counts_evidence_levels(self):
        self._report()
        status, body = self.call(
            "GET", f"/v1/projects/{self.pid}/cases", token=self.token)
        self.assertEqual(status, 200, body)
        self.assertIn("evidence_levels", body)
        self.assertEqual(body["evidence_levels"]["basis"], "listed_cases")
        case = [c for c in body["cases"] if c["batch_id"] == self.batch["id"]][0]
        self.assertEqual(case["evidence"]["files"], 1)
        self.assertEqual(case["evidence"]["by_level"]["E0_HELD"], 1)


if __name__ == "__main__":
    unittest.main()
