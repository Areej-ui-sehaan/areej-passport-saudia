"""PR-50: the §29 acceptance suite, executed rather than described.

§29 is unusual among the PRD's rows in that it says how a test must be *run*: on the
B-047 fixture plus a second isolated organisation, in a clean environment, recording the
actor, the starting version, the expected events, the visible result and the export
verdict — and passing only when those last three agree.

These tests hold the suite to that. They do not re-test the domain (PR-01…PR-49 do
that); they test that the suite really executes the paths, that a dissent is reported
instead of rounded up, that each path leaves three different records behind, that the
required automation is split into the two tiers §29 names, and that the compatibility
position is reported per supported manifest version rather than asserted.
"""
import io
import json
import os
import tempfile
import unittest

from contextlib import redirect_stdout

from app import acceptance_suite as suite
from app.errors import ApiError
from app.seed import FARAH
from tests.support import actor, seeded_store, signed_release


class Pr50Case(unittest.TestCase):
    """One executed suite, shared by the read-only tests below.

    The run is expensive (seven paths, nine automation classes, a contended seal), and
    every assertion here is about what it left behind, so it is executed once. Tests
    that need to break something use their own store.
    """

    @classmethod
    def setUpClass(cls):
        cls.store = seeded_store()
        cls.base_batches = cls.store.q1("SELECT COUNT(*) AS n FROM batches")["n"]
        cls.base_orgs = cls.store.q1("SELECT COUNT(*) AS n FROM organisations")["n"]
        cls.report = suite.run_suite(cls.store, actor(cls.store, FARAH))
        cls.run_id = cls.report["run_id"]

    def path(self, test_id):
        return next(row for row in self.report["paths"] if row["test_id"] == test_id)


class TestSchema(Pr50Case):
    def test_the_three_tables_exist_with_the_columns_the_run_writes(self):
        names = {row["name"] for row in self.store.q(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"acceptance_runs", "acceptance_paths",
                         "acceptance_artefacts"} <= names)
        columns = {row["name"] for row in self.store.q(
            "PRAGMA table_info(acceptance_paths)")}
        self.assertTrue({"actor_person", "starting_version", "expected_events_json",
                         "observed_events_json", "visible_result_ref", "events_ref",
                         "export_ref", "export_verdict", "dissenting_json",
                         "probes_json", "notes_json", "verdict"} <= columns)

    def test_the_run_row_records_its_environment_and_its_second_organisation(self):
        row = dict(self.store.q1("SELECT * FROM acceptance_runs WHERE id=?",
                                 (self.run_id,)))
        self.assertEqual(row["fixture"], suite.FIXTURE)
        self.assertIn("clean", row["environment"])
        self.assertEqual(row["second_org_id"], suite.SECOND_ORG)
        self.assertTrue(row["second_project_id"])
        self.assertIsNotNone(row["finished_at"])
        self.assertEqual(row["performed_by"], FARAH)
        self.assertEqual(row["verdict"], "PASS")

    def test_every_path_leaves_three_artefacts_of_three_different_kinds(self):
        for path in self.report["paths"]:
            rows = [dict(row) for row in self.store.q(
                "SELECT kind, digest, payload_json FROM acceptance_artefacts "
                "WHERE run_id=? AND test_id=? ORDER BY kind",
                (self.run_id, path["test_id"]))]
            kinds = [row["kind"] for row in rows]
            self.assertEqual(kinds, ["EVENTS", "EXPORT", "VISIBLE_RESULT"],
                             path["test_id"])
            digests = {row["digest"] for row in rows}
            self.assertEqual(len(digests), 3, path["test_id"])

    def test_the_run_and_the_automation_are_stored_as_artefacts_too(self):
        kinds = {row["kind"] for row in self.store.q(
            "SELECT kind FROM acceptance_artefacts WHERE run_id=?", (self.run_id,))}
        self.assertTrue({"AUTOMATION", "COMPATIBILITY"} <= kinds)


class TestTheSevenPaths(Pr50Case):
    def test_the_suite_passes_and_runs_the_seven_paths_in_order(self):
        self.assertEqual(self.report["verdict"], "PASS")
        self.assertTrue(self.report["passed"])
        self.assertEqual(self.report["paths_verdict"], "PASS")
        self.assertEqual([row["test_id"] for row in self.report["paths"]],
                         [row["test"] for row in suite.PATHS])

    def test_each_path_records_the_actor_starting_version_and_expected_events(self):
        for row in self.report["paths"]:
            definition = suite.PATH_INDEX[row["test_id"]]
            self.assertEqual(row["prs"], definition["prs"])
            self.assertTrue(row["actor"])
            self.assertIn("revision", row["starting_version"])
            self.assertTrue(row["expected_events"])
            self.assertTrue(row["claim"])
            self.assertEqual(row["pass_criterion"], definition["pass_criterion"])

    def test_a_path_passes_only_when_all_three_artefacts_agree(self):
        for row in self.report["paths"]:
            self.assertEqual(row["dissent"], [], row["test_id"])
            self.assertEqual(row["checks"], {
                "visible_result_agrees": True, "persisted_events_agree": True,
                "independent_export_agrees": True, "negative_probes_refused": True},
                row["test_id"])
            refs = suite.evidence_refs(self.store, self.run_id, row["test_id"])
            self.assertTrue(refs["distinct"])
            self.assertTrue(refs["resolvable"])

    def test_the_expected_events_were_observed_in_order(self):
        for row in self.report["paths"]:
            observed = row["observed_events"]
            position = 0
            for action in observed:
                if position < len(row["expected_events"]) \
                        and action == row["expected_events"][position]:
                    position += 1
            self.assertEqual(position, len(row["expected_events"]), row["test_id"])

    def test_every_probe_recorded_what_answered_it(self):
        """A probe is a refusal *with a code*, or an explicit admission — never a shrug."""
        for row in self.report["paths"]:
            for probe in row["probes"]:
                self.assertIn(probe["expect"], ("REFUSED", "ADMITTED", "HOLDS"))
                self.assertTrue(probe["ok"], (row["test_id"], probe["probe"]))
                self.assertIsInstance(probe["probe"], str)
                if probe["expect"] == "REFUSED":
                    self.assertTrue(probe["code"], (row["test_id"], probe["probe"]))
                    self.assertTrue(probe["refused"])

    def test_the_named_refusals_are_named_rather_than_generic(self):
        expected = {
            "A01": {"INVITE_RECIPIENT_MISMATCH", "INVITE_EXPIRED", "INVITE_INVALID",
                    "NOT_FOUND"},
            "A02": {"DUPLICATE_ASSET_BINDING", "AMBIGUOUS_ASSET_BINDING",
                    "REMAINDER_EXCEEDED", "SUBMISSION_BLOCKED"},
            "A03": {"MISSING_BASIS", "REVIEW_TRANSITION_INVALID",
                    "HANDOFF_RECEIPT_FINAL"},
            "A04": {"SUBMISSION_BLOCKED", "SUBMISSION_ALREADY_SEALED"},
            "A05": {"SIGNER_MISMATCH", "CHALLENGE_ALREADY_USED",
                    "REVISION_SUPERSEDED"},
            "A06": {"HOLD_ACTIVE", "VALIDATION_FAILED"},
            "A07": {"VERIFIER_MUST_DIFFER", "MISSING_BASIS", "NOT_FOUND"},
        }
        for test_id, codes in expected.items():
            observed = {probe["code"] for probe in self.path(test_id)["probes"]}
            self.assertTrue(codes <= observed, (test_id, codes - observed))

    def test_the_visible_result_is_a_screen_and_the_export_is_a_package(self):
        for row in self.report["paths"]:
            visible = json.loads(self.store.q1(
                "SELECT payload_json FROM acceptance_artefacts WHERE id=?",
                (suite.evidence_refs(self.store, self.run_id,
                                     row["test_id"])["visible_result_ref"],))
                ["payload_json"])
            self.assertEqual(visible["view"]["screen"], "/app/status")
            self.assertIn("status", visible["view"])
            self.assertIn("holds", visible["view"])
            export = json.loads(self.store.q1(
                "SELECT payload_json FROM acceptance_artefacts WHERE id=?",
                (suite.evidence_refs(self.store, self.run_id,
                                     row["test_id"])["export_ref"],))
                ["payload_json"])
            self.assertTrue(export["package_id"])
            self.assertTrue(export["agrees"])
            self.assertEqual(export["verdicts"]["scope"], "within_scope")

    def test_the_notes_carry_what_the_path_measured(self):
        a02 = self.path("A02")["notes"]
        self.assertEqual(a02["remaining_parent_litres"], "0")
        self.assertEqual(a02["declarations_missing_product"], 1)
        self.assertEqual(a02["refused_allocation_code"], "REMAINDER_EXCEEDED")
        self.assertEqual(a02["allocations"], {"committed": 12, "refused": 6})
        a07 = self.path("A07")["notes"]
        self.assertIn("AFTER_EXPIRY", a07["late_flags"])
        self.assertEqual(a07["derived_outcome"], "UNKNOWN")
        self.assertIn("AWAITING_DESTINATION_RECORD", a07["open_trip_codes"])
        self.assertEqual(len(a07["closeout_outcomes"]), 3)
        self.assertTrue(self.path("A05")["notes"]["submissions"])
        digests = list(self.path("A05")["notes"]["attachment_digests"].values())
        self.assertEqual(len(set(digests)), 2)

    def test_run_report_reads_the_run_back_without_re_running_it(self):
        report = suite.run_report(self.store, self.run_id)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(len(report["paths"]), 7)
        self.assertEqual(report["automation_verdict"], "PASS")
        self.assertEqual(report["paths"][0]["refs"]["visible_result_ref"],
                         self.path("A01")["artefacts"]["visible_result_ref"])
        self.assertEqual(report["compatibility"],
                         self.report["compatibility"])
        latest = suite.run_report(self.store)
        self.assertEqual(latest["run_id"], self.run_id)

    def test_an_unknown_run_or_path_is_refused_and_named(self):
        with self.assertRaises(ApiError) as ctx:
            suite.run_report(self.store, "RUN-DOES-NOT-EXIST")
        self.assertEqual(ctx.exception.code, "RUN_NOT_FOUND")
        with self.assertRaises(ApiError) as ctx:
            suite.evidence_refs(self.store, self.run_id, "A99")
        self.assertEqual(ctx.exception.code, "PATH_NOT_RECORDED")


class TestCleanEnvironment(Pr50Case):
    def test_the_run_does_not_edit_the_store_it_records_itself_in(self):
        self.assertEqual(self.store.q1("SELECT COUNT(*) AS n FROM batches")["n"],
                         self.base_batches)
        self.assertEqual(self.store.q1("SELECT COUNT(*) AS n FROM organisations")["n"],
                         self.base_orgs)
        self.assertEqual(self.store.q1("SELECT COUNT(*) AS n FROM submissions")["n"], 0)

    def test_each_path_gets_the_fixture_as_if_just_installed(self):
        """A05 seals two revisions; A01 still starts from zero sealed submissions."""
        both = suite.run_suite(self.store, actor(self.store, FARAH),
                               paths=["A05", "A01"],
                               include_automation=False)
        self.assertEqual(both["paths_verdict"], "PASS")
        self.assertEqual(self.path("A05")["observed_events"][:1],
                         both["paths"][0]["observed_events"][:1])

    def test_sharing_one_store_is_possible_and_then_it_does_edit_it(self):
        shared = seeded_store()
        report = suite.run_suite(shared, actor(shared, FARAH),
                                 paths=["A05"], fresh_per_path=False,
                                 include_automation=False)
        self.assertEqual(report["paths_verdict"], "PASS")
        self.assertGreater(
            shared.q1("SELECT COUNT(*) AS n FROM submissions")["n"], 0)

    def test_a_second_run_over_the_same_store_passes_too(self):
        again = suite.run_suite(self.store, actor(self.store, FARAH),
                                paths=["A04"], include_automation=False)
        self.assertEqual(again["paths_verdict"], "PASS")
        self.assertNotEqual(again["run_id"], self.run_id)

    def test_an_unknown_path_is_refused_with_the_available_list(self):
        with self.assertRaises(ApiError) as ctx:
            suite.run_suite(self.store, actor(self.store, FARAH), paths=["A99"],
                            include_automation=False)
        self.assertEqual(ctx.exception.code, "PATH_UNKNOWN")
        self.assertEqual(sorted(ctx.exception.extra["available"]),
                         ["A01", "A02", "A03", "A04", "A05", "A06", "A07"])


class TestDissentIsReported(unittest.TestCase):
    """A suite that cannot fail is decoration; these tests break it on purpose."""

    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.original = dict(suite._PATH_FUNCS)

    def tearDown(self):
        suite._PATH_FUNCS.clear()
        suite._PATH_FUNCS.update(self.original)

    def _run(self, test_id="A05"):
        return suite.run_suite(self.store, self.admin, paths=[test_id],
                               include_automation=False)

    def test_a_path_whose_events_disagree_is_incomplete_not_passed(self):
        real = suite._PATH_FUNCS["A05"]

        def wrong_events(ctx):
            info = real(ctx)
            info["expected_events"] = tuple(info["expected_events"]) + (
                "AN_EVENT_THAT_NEVER_HAPPENED",)
            return info

        suite._PATH_FUNCS["A05"] = wrong_events
        report = self._run()
        self.assertEqual(report["verdict"], "INCOMPLETE")
        self.assertEqual(report["paths"][0]["dissent"], ["persisted_events"])
        self.assertFalse(report["paths"][0]["checks"]["persisted_events_agree"])
        self.assertFalse(report["passed"])

    def test_a_path_whose_screen_disagrees_is_incomplete(self):
        real = suite._PATH_FUNCS["A05"]

        def wrong_screen(ctx):
            info = real(ctx)
            info["visible"]["markers"] = list(info["visible"]["markers"]) + [
                "a marker nobody rendered"]
            return info

        suite._PATH_FUNCS["A05"] = wrong_screen
        report = self._run()
        self.assertEqual(report["verdict"], "INCOMPLETE")
        self.assertEqual(report["paths"][0]["dissent"], ["visible_result"])

    def test_a_path_whose_export_disagrees_is_incomplete(self):
        real = suite._PATH_FUNCS["A05"]

        def wrong_export(ctx):
            info = real(ctx)
            info["export"]["agrees"] = False
            return info

        suite._PATH_FUNCS["A05"] = wrong_export
        report = self._run()
        self.assertEqual(report["verdict"], "INCOMPLETE")
        self.assertEqual(report["paths"][0]["dissent"], ["independent_export"])

    def test_an_unrefused_probe_fails_the_path(self):
        real = suite._PATH_FUNCS["A05"]

        def accepted_probe(ctx):
            info = real(ctx)
            info["probes"] = [{"probe": "a negative that was accepted",
                               "expect": "REFUSED", "ok": False, "refused": False,
                               "code": None, "status": 200, "detail": "accepted"}]
            return info

        suite._PATH_FUNCS["A05"] = accepted_probe
        report = self._run()
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["paths"][0]["dissent"], ["negative_probes"])
        stored = dict(self.store.q1(
            "SELECT dissenting_json, verdict FROM acceptance_paths "
            "WHERE run_id=?", (report["run_id"],)))
        self.assertEqual(json.loads(stored["dissenting_json"]), ["negative_probes"])
        self.assertEqual(stored["verdict"], "FAIL")

    def test_a_killed_environment_is_reported_not_swallowed(self):
        def exploding(_ctx):
            raise RuntimeError("the fixture did not come back")

        suite._PATH_FUNCS["A05"] = exploding
        with self.assertRaises(RuntimeError):
            self._run()
        # The run row exists and is still PENDING: the run did not quietly claim a pass.
        row = dict(self.store.q1("SELECT verdict, finished_at FROM acceptance_runs"))
        self.assertEqual(row["verdict"], "PENDING")
        self.assertIsNone(row["finished_at"])


class TestAutomation(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)

    def test_the_two_tiers_are_the_two_sets_of_classes_s29_names(self):
        every = [row["class"] for row in suite.AUTOMATION
                 if row["tier"] == "ON_EVERY_CHANGE"]
        candidate = [row["class"] for row in suite.AUTOMATION
                     if row["tier"] == "RELEASE_CANDIDATE"]
        self.assertEqual(every, ["SCHEMA", "POLICY", "UNIT_CONVERSION",
                                 "CLOCK_BOUNDARY", "AUTHORISATION"])
        self.assertEqual(candidate, ["CONTENTION", "REPLAY", "FILE_INTEGRITY",
                                     "EXPORT"])

    def test_every_class_passes_on_this_tree(self):
        report = suite.run_automation(self.store, self.admin)
        self.assertEqual(report["verdict"], "PASS", [
            (row["class"], [check["name"] for check in row["checks"]
                            if not check["ok"]]) for row in report["classes"]])
        self.assertEqual(len(report["classes"]), 9)
        for row in report["classes"]:
            self.assertTrue(row["checks"], row["class"])
            self.assertEqual(row["verdict"], "PASS")
            self.assertTrue(row["requirement"])

    def test_a_tier_can_be_run_alone(self):
        report = suite.run_automation(self.store, self.admin,
                                      tiers=["RELEASE_CANDIDATE"])
        self.assertEqual(sorted(row["class"] for row in report["classes"]),
                         ["CONTENTION", "EXPORT", "FILE_INTEGRITY", "REPLAY"])
        self.assertEqual(report["verdict"], "PASS")

    def test_the_classes_catch_the_things_they_claim_to(self):
        """Each class is asked for the names of its checks, so a silent class is a bug."""
        report = suite.run_automation(self.store, self.admin)
        names = {row["class"]: [check["name"] for check in row["checks"]]
                 for row in report["classes"]}
        self.assertTrue(any("re-opening" in name for name in names["SCHEMA"]))
        self.assertTrue(any("draft policy" in name for name in names["POLICY"]))
        self.assertTrue(any("unknown unit" in name
                            for name in names["UNIT_CONVERSION"]))
        self.assertTrue(any("exactly at effective_to" in name
                            for name in names["CLOCK_BOUNDARY"]))
        self.assertTrue(any("MFA" in name for name in names["AUTHORISATION"]))
        self.assertTrue(any("exactly one submission" in name
                            for name in names["CONTENTION"]))
        self.assertTrue(any("repeated receipt" in name for name in names["REPLAY"]))
        self.assertTrue(any("one changed byte" in name
                            for name in names["FILE_INTEGRITY"]))
        self.assertTrue(any("trust gaps" in name for name in names["EXPORT"]))

    def test_a_failing_check_fails_the_class_and_the_report(self):
        original = suite._AUTOMATION_RUNNERS["UNITS" if False else "UNIT_CONVERSION"]

        def failing(_person_id, _at):
            return [suite._check("a check that fails", False, "because it does")]

        suite._AUTOMATION_RUNNERS["UNIT_CONVERSION"] = failing
        try:
            report = suite.run_automation(self.store, self.admin,
                                          tiers=["ON_EVERY_CHANGE"])
        finally:
            suite._AUTOMATION_RUNNERS["UNIT_CONVERSION"] = original
        self.assertEqual(report["verdict"], "FAIL")
        failed = [row for row in report["classes"]
                  if row["class"] == "UNIT_CONVERSION"][0]
        self.assertEqual(failed["verdict"], "FAIL")
        self.assertFalse(failed["checks"][0]["ok"])

    def test_a_raising_class_is_reported_with_its_exception(self):
        original = suite._AUTOMATION_RUNNERS["EXPORT"]

        def raising(_person_id, _at):
            raise RuntimeError("the export path is unavailable")

        suite._AUTOMATION_RUNNERS["EXPORT"] = raising
        try:
            report = suite.run_automation(self.store, self.admin,
                                          tiers=["RELEASE_CANDIDATE"])
        finally:
            suite._AUTOMATION_RUNNERS["EXPORT"] = original
        failed = [row for row in report["classes"] if row["class"] == "EXPORT"][0]
        self.assertEqual(failed["verdict"], "FAIL")
        self.assertIn("RuntimeError", failed["checks"][0]["detail"])
        self.assertEqual(report["verdict"], "FAIL")

    def test_an_unknown_tier_is_refused(self):
        with self.assertRaises(ApiError) as ctx:
            suite.run_automation(self.store, self.admin, tiers=["WHENEVER"])
        self.assertEqual(ctx.exception.code, "TIER_UNKNOWN")

    def test_a_failing_automation_class_fails_the_whole_run(self):
        original = suite._AUTOMATION_RUNNERS["SCHEMA"]
        suite._AUTOMATION_RUNNERS["SCHEMA"] = lambda _person, _at: [
            suite._check("a schema check that fails", False, "for this test")]
        try:
            report = suite.run_suite(self.store, self.admin,
                                     paths=["A01"], include_automation=True)
        finally:
            suite._AUTOMATION_RUNNERS["SCHEMA"] = original
        self.assertEqual(report["paths_verdict"], "PASS")
        self.assertEqual(report["automation_verdict"], "FAIL")
        self.assertEqual(report["verdict"], "FAIL")

    def test_a_run_without_automation_says_so_instead_of_passing(self):
        report = suite.run_suite(self.store, self.admin, paths=["A01"],
                                 include_automation=False)
        self.assertEqual(report["automation_verdict"], "SKIPPED")
        self.assertEqual(report["verdict"], "INCOMPLETE")
        self.assertFalse(report["passed"])


class TestCompatibility(Pr50Case):
    def test_the_position_is_reported_per_supported_format(self):
        formats = self.report["compatibility"]["formats"]
        self.assertTrue(formats)
        for row in formats:
            self.assertTrue(row["format_version"])
            self.assertIsInstance(row["profiles"], list)
            self.assertIsInstance(row["gaps"], list)
            self.assertIn("covered", row)

    def test_the_gaps_are_named_rather_than_summarised(self):
        gaps = self.report["compatibility_gaps"]
        self.assertTrue(gaps)
        for format_version, codes in gaps.items():
            self.assertTrue(format_version)
            self.assertTrue(codes)
            self.assertTrue(all(code.isupper() for code in codes))

    def test_a_compatibility_gap_does_not_make_the_suite_lie(self):
        """The suite reports the gap; it does not claim coverage it does not have."""
        self.assertTrue(self.report["compatibility_gaps"])
        self.assertTrue(any(not row["covered"]
                            for row in self.report["compatibility"]["formats"]))
        self.assertEqual(self.report["verdict"], "PASS")
        self.assertEqual(self.report["compatibility_covered_formats"],
                         [row["format_version"]
                          for row in self.report["compatibility"]["formats"]
                          if row["covered"]])


class TestGateBridge(Pr50Case):
    """§29's evidence is what PR-47's register needs; the refs are read, not typed."""

    def test_the_paths_are_recorded_in_the_acceptance_register(self):
        store = seeded_store()
        report = suite.run_suite(store, actor(store, FARAH), paths=["A01", "A05"],
                                 include_automation=False)
        release = signed_release(store)
        rows = suite.record_with_gate(
            store, report["run_id"], release_ref=release,
            actor=actor(store, "PER-MEERA-DEMO"),
            approved_by_person="PER-ROHAN-DEMO")
        self.assertEqual([row["test_id"] for row in rows], ["A01", "A05"])
        for row in rows:
            self.assertEqual(row["result"], "PASS")
            self.assertTrue(row["test_record_id"].startswith("ATR-"))
        stored = store.q(
            "SELECT visible_result_ref, events_ref, export_ref FROM acceptance_tests "
            "WHERE release_ref=? ORDER BY test_id", (release,))
        for row in stored:
            refs = [row["visible_result_ref"], row["events_ref"], row["export_ref"]]
            self.assertEqual(len(set(refs)), 3)
            for ref in refs:
                self.assertIsNotNone(store.q1(
                    "SELECT 1 FROM acceptance_artefacts WHERE id=?", (ref,)))

    def test_a_pass_without_an_independent_approver_is_refused(self):
        store = seeded_store()
        report = suite.run_suite(store, actor(store, FARAH), paths=["A01"],
                                 include_automation=False)
        release = "REL-NO-APPROVER"
        with self.assertRaises(ApiError) as ctx:
            suite.record_with_gate(store, report["run_id"], release_ref=release,
                                   actor=actor(store, "PER-MEERA-DEMO"))
        self.assertEqual(ctx.exception.code, "TEST_APPROVER_MISSING")
        with self.assertRaises(ApiError) as ctx:
            suite.record_with_gate(store, report["run_id"], release_ref=release,
                                   actor=actor(store, "PER-MEERA-DEMO"),
                                   approved_by_person=FARAH)
        self.assertEqual(ctx.exception.code, "TEST_APPROVED_BY_ITS_PERFORMER")

    def test_handing_evidence_to_the_register_needs_the_assessment_role(self):
        store = seeded_store()
        report = suite.run_suite(store, actor(store, FARAH), paths=["A01"],
                                 include_automation=False)
        release = "REL-WRONG-ROLE"
        with self.assertRaises(ApiError) as ctx:
            suite.record_with_gate(store, report["run_id"], release_ref=release,
                                   actor=actor(store, "PER-KABIR-DEMO"),
                                   approved_by_person="PER-ROHAN-DEMO")
        self.assertEqual(ctx.exception.code, "OUT_OF_SCOPE")


class TestTheCommandLine(unittest.TestCase):
    """The harness is runnable, not just importable."""

    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="bp-pr50-cli-")
        self.db = os.path.join(self.directory, "pilot.db")

    def tearDown(self):
        for name in os.listdir(self.directory):
            os.remove(os.path.join(self.directory, name))
        os.rmdir(self.directory)

    def _cli(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = suite._cli(argv + ["--db", self.db])
        return code, out.getvalue()

    def test_run_prints_the_seven_paths_and_the_two_tiers(self):
        code, text = self._cli(["run"])
        self.assertEqual(code, 0)
        self.assertIn("verdict PASS", text)
        for test_id in ("A01", "A02", "A03", "A04", "A05", "A06", "A07"):
            self.assertIn(test_id, text)
        self.assertIn("[ON_EVERY_CHANGE] SCHEMA", text)
        self.assertIn("[RELEASE_CANDIDATE] CONTENTION", text)
        self.assertIn("compatibility batch-passport-export/1", text)

    def test_json_output_is_the_report_and_report_reads_it_back(self):
        code, text = self._cli(["run", "--paths", "A01", "--json"])
        self.assertEqual(code, 0)
        report = json.loads(text)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual([row["test_id"] for row in report["paths"]], ["A01"])
        code, text = self._cli(["report", "--run", report["run_id"], "--json"])
        self.assertEqual(code, 0)
        read_back = json.loads(text)
        self.assertEqual(read_back["run_id"], report["run_id"])
        self.assertEqual(read_back["verdict"], "PASS")

    def test_a_bad_path_is_refused_by_name(self):
        code, text = self._cli(["run", "--paths", "A99"])
        self.assertEqual(code, 2)
        self.assertIn("PATH_UNKNOWN", text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
