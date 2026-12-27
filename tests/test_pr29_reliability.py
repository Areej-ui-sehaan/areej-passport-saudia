"""PR-29 availability and usability (ADR 39, PRD 11).

The objective is a measured one: 99.9% availability for core reads and writes,
a 95th percentile under two seconds for case detail and three seconds for a
normal commit, reported with the 50th and 99th percentiles, the errors and the
sample sizes.  These tests pin the accounting rather than the machine's speed:
percentiles are checked on known latencies, staleness on sequence evidence, and
the release gate on the recorded verdict.
"""
from __future__ import annotations

import json
import unittest

from app import loadtest, reliability
from app.errors import ApiError
from app.seed import FARAH
from tests.support import actor, project_id, seeded_store


def read_sample(latency, *, served=10, head=10, session_ref="W-01",
                outcome="OK", operation="case_detail", **extra):
    sample = {"operation": operation, "session_ref": session_ref,
              "latency_ms": latency, "outcome": outcome,
              "served_seq": served, "head_seq": head}
    sample.update(extra)
    return sample


def write_sample(latency, *, session_ref="W-01", outcome="OK",
                 operation="case_commit", error_code=""):
    return {"operation": operation, "session_ref": session_ref,
            "latency_ms": latency, "outcome": outcome,
            "error_code": error_code}


class AvailabilityFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)
        self.pid = project_id(self.store)
        self.batch = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id", (self.pid,))
        self.batch_id = self.batch["id"]

    def open(self, **kw):
        kw.setdefault("project_id", self.pid)
        kw.setdefault("target_concurrency", 2)
        kw.setdefault("target_case_revisions", 0)
        kw.setdefault("write_ratio", 0.5)
        kw.setdefault("planned_minutes", 0.01)
        kw.setdefault("min_samples", 4)
        return reliability.open_window(self.store, self.admin, **kw)

    def close(self, window, *, actual_minutes=0.01):
        return reliability.close_window(self.store, self.admin,
                                        window["window_id"],
                                        actual_minutes=actual_minutes)

    def green_window(self):
        """A window whose measured profile is met with room to spare."""
        window = self.open()
        reliability.record_samples(self.store, self.admin, window["window_id"], [
            read_sample(100.0, session_ref="W-01"),
            read_sample(120.0, session_ref="W-02"),
            write_sample(150.0, session_ref="W-01"),
            write_sample(180.0, session_ref="W-02"),
        ])
        return window


class TestPercentiles(unittest.TestCase):
    def test_nearest_rank_percentiles_and_sample_size(self):
        values = [float(v) for v in range(1, 101)]  # 1..100
        stats = reliability.percentiles(values)
        self.assertEqual(stats["samples"], 100)
        self.assertEqual(stats["p50_ms"], 50.0)
        self.assertEqual(stats["p95_ms"], 95.0)
        self.assertEqual(stats["p99_ms"], 99.0)
        self.assertEqual(stats["max_ms"], 100.0)
        stats = reliability.percentiles([7.0])
        self.assertEqual((stats["p50_ms"], stats["p95_ms"], stats["p99_ms"]),
                         (7.0, 7.0, 7.0))
        empty = reliability.percentiles([])
        self.assertEqual(empty["samples"], 0)
        self.assertIsNone(empty["p95_ms"])

    def test_percentiles_are_ordered(self):
        stats = reliability.percentiles([5, 3000, 12, 40, 900, 1])
        self.assertLessEqual(stats["p50_ms"], stats["p95_ms"])
        self.assertLessEqual(stats["p95_ms"], stats["p99_ms"])
        self.assertLessEqual(stats["p99_ms"], stats["max_ms"])


class TestOperationRegistry(unittest.TestCase):
    def test_core_operations_are_named_and_signing_is_excluded(self):
        self.assertEqual(reliability.operation_kind("case_detail"), "CORE_READ")
        self.assertEqual(reliability.operation_kind("case_commit"), "CORE_WRITE")
        with self.assertRaises(ApiError) as ctx:
            reliability.operation_kind("signing_complete")
        self.assertEqual(ctx.exception.code, "NOT_A_CORE_OPERATION")
        self.assertIn("signing_complete",
                      ctx.exception.extra["excluded_operations"])
        self.assertIn("external signing completion",
                      ctx.exception.extra["excluded_labels"])
        with self.assertRaises(ApiError) as ctx:
            reliability.operation_kind("something_else")
        self.assertEqual(ctx.exception.code, "OPERATION_UNKNOWN")

    def test_targets_state_the_pilot_profile_and_the_stale_rule(self):
        targets = reliability.targets()
        self.assertEqual(targets["availability"], 0.999)
        self.assertEqual(targets["read_p95_ms"], 2000.0)
        self.assertEqual(targets["write_p95_ms"], 3000.0)
        self.assertEqual(targets["measurement"]["target_concurrency"], 50)
        self.assertEqual(targets["measurement"]["target_case_revisions"], 100000)
        self.assertEqual(targets["measurement"]["planned_minutes"], 30)
        self.assertEqual(targets["stale_reads_count_as"],
                         "NOT_A_SUCCESSFUL_LIVE_READ")
        self.assertEqual(targets["safety_defect_effect"], "RELEASE_BLOCKED")


class TestSampleValidation(AvailabilityFixture):
    def test_a_read_without_sequence_evidence_cannot_count(self):
        window = self.open()
        for sample in [{"operation": "case_detail", "session_ref": "W-01",
                        "latency_ms": 100.0, "outcome": "OK"},
                       read_sample(100.0, served="x")]:
            with self.assertRaises(ApiError) as ctx:
                reliability.record_samples(self.store, self.admin,
                                           window["window_id"], [sample])
            self.assertEqual(ctx.exception.code, "FRESHNESS_UNRECORDED")
            self.assertEqual(ctx.exception.next_actions,
                             ["SEND_SERVED_SEQ_AND_HEAD_SEQ"])

    def test_impossible_and_contradicted_freshness_are_refused(self):
        window = self.open()
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(self.store, self.admin, window["window_id"],
                                       [read_sample(10.0, served=11, head=10)])
        self.assertEqual(ctx.exception.code, "IMPOSSIBLE_FRESHNESS")
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(
                self.store, self.admin, window["window_id"],
                [read_sample(10.0, served=9, head=10, fresh=True)])
        self.assertEqual(ctx.exception.code, "FRESHNESS_CONTRADICTED")
        self.assertEqual(ctx.exception.extra["derived"], "STALE")

    def test_malformed_samples_and_unknown_operations_are_refused(self):
        window = self.open()
        cases = {
            "OPERATION_UNKNOWN": {"operation": "mystery", "session_ref": "W-01",
                                  "latency_ms": 1, "outcome": "OK"},
            "SESSION_REQUIRED": {"operation": "case_commit", "session_ref": "",
                                 "latency_ms": 1, "outcome": "OK"},
            "INVALID_LATENCY": {"operation": "case_commit", "session_ref": "W-01",
                                "latency_ms": -1, "outcome": "OK"},
            "INVALID_OUTCOME": {"operation": "case_commit", "session_ref": "W-01",
                                "latency_ms": 1, "outcome": "MAYBE"},
        }
        for code, sample in cases.items():
            with self.assertRaises(ApiError) as ctx:
                reliability.record_samples(self.store, self.admin,
                                           window["window_id"], [sample])
            self.assertEqual(ctx.exception.code, code, code)
            self.assertEqual(ctx.exception.extra["sample_index"], 0)
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(self.store, self.admin,
                                       window["window_id"], [])
        self.assertEqual(ctx.exception.code, "SAMPLES_REQUIRED")
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(
                self.store, self.admin, window["window_id"],
                [write_sample(1.0)] * (reliability.MAX_SAMPLES_PER_BATCH + 1))
        self.assertEqual(ctx.exception.code, "SAMPLE_BATCH_TOO_LARGE")

    def test_signing_latency_is_not_a_core_sample(self):
        window = self.open()
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(self.store, self.admin, window["window_id"],
                                       [{"operation": "signing_complete",
                                         "session_ref": "W-01",
                                         "latency_ms": 900.0, "outcome": "OK"}])
        self.assertEqual(ctx.exception.code, "NOT_A_CORE_OPERATION")
        self.assertEqual(ctx.exception.status, 422)

    def test_window_arithmetic_and_the_single_open_window_rule(self):
        window = self.open()
        with self.assertRaises(ApiError) as ctx:
            self.open()
        self.assertEqual(ctx.exception.code, "WINDOW_ALREADY_OPEN")
        self.assertEqual(ctx.exception.extra["window_id"], window["window_id"])
        with self.assertRaises(ApiError) as ctx:
            self.open(project_id=None, write_ratio=1.0)
        self.assertEqual(ctx.exception.code, "INVALID_WRITE_RATIO")
        with self.assertRaises(ApiError) as ctx:
            self.open(project_id=None, target_concurrency=0)
        self.assertEqual(ctx.exception.code, "INVALID_PROFILE")
        # The declared profile is frozen at open time: a small rehearsal can
        # never be re-labelled as the pilot profile afterwards.
        self.assertFalse(window["declared_profile"]["pilot_profile"])
        pilot = self.open(project_id=None, target_concurrency=50,
                          target_case_revisions=100000, planned_minutes=30)
        self.assertTrue(pilot["declared_profile"]["pilot_profile"])

    def test_measurement_requires_mfa(self):
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            reliability.open_window(self.store, weak, project_id=self.pid)
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        window = self.open()
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(self.store, weak, window["window_id"],
                                       [write_sample(1.0)])
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")


class TestLiveReadAndFreshness(AvailabilityFixture):
    def test_the_live_read_states_the_watermark_it_was_served_at(self):
        result = reliability.read_case_detail(self.store, self.admin, self.batch_id)
        freshness = result["freshness"]
        self.assertEqual(freshness["served_seq"], freshness["head_seq"])
        self.assertEqual(freshness["state"], "LIVE")
        self.assertEqual(freshness["stale_after_seconds"], 30)
        self.assertTrue(freshness["confirmed_at"])
        self.assertEqual(result["batch"]["id"], self.batch_id)
        self.assertEqual(reliability.freshness_state(freshness), "LIVE")

    def test_authority_is_hidden_after_thirty_seconds_without_confirmation(self):
        freshness = {"served_seq": 12, "head_seq": 12,
                     "confirmed_at": "2026-12-27T10:00:00Z"}
        self.assertEqual(reliability.freshness_state(
            freshness, at="2026-12-27T10:00:00Z"), "LIVE")
        self.assertEqual(reliability.freshness_state(
            freshness, at="2026-12-27T10:00:30Z"), "LIVE")
        # One second past the confirmation window: no claim of current
        # authority is allowed any more (PRD 11, status freshness objective).
        self.assertEqual(reliability.freshness_state(
            freshness, at="2026-12-27T10:00:31Z"), "UNCONFIRMED")
        self.assertEqual(reliability.freshness_state(
            {"served_seq": 12, "head_seq": 12}), "UNCONFIRMED")

    def test_a_read_behind_the_head_is_stale(self):
        self.assertEqual(reliability.freshness_state(
            {"served_seq": 9, "head_seq": 10,
             "confirmed_at": "2026-12-27T10:00:00Z"},
            at="2026-12-27T10:00:01Z"), "STALE")
        self.assertEqual(reliability.freshness_state(
            {"served_seq": 9, "head_seq": 10}), "STALE")
        self.assertEqual(reliability.freshness_state({}), "UNCONFIRMED")
        self.assertEqual(reliability.freshness_state(None), "UNCONFIRMED")


class TestReport(AvailabilityFixture):
    def test_a_stale_read_is_never_a_successful_live_read(self):
        window = self.open()
        reliability.record_samples(self.store, self.admin, window["window_id"], [
            read_sample(100.0, served=10, head=10, session_ref="W-01"),
            read_sample(110.0, served=10, head=11, session_ref="W-02"),
            write_sample(120.0, session_ref="W-01"),
            write_sample(130.0, session_ref="W-02"),
        ])
        report = self.close(window)
        self.assertEqual(report["sample_size"], 4)
        self.assertEqual(report["successes"], 3)
        self.assertEqual(report["stale_reads"], 1)
        self.assertEqual(report["availability"], 0.75)
        self.assertEqual(report["operations"]["case_detail"]["stale"], 1)
        self.assertEqual(report["operations"]["case_detail"]["successes"], 1)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("AVAILABILITY_BELOW_TARGET", report["blocking_reasons"])
        self.assertTrue(report["release_blocked"])

    def test_all_green_window_reports_percentiles_and_sample_sizes(self):
        window = self.green_window()
        report = self.close(window)
        self.assertEqual(report["verdict"], "PASS")
        self.assertFalse(report["release_blocked"])
        self.assertEqual(report["availability"], 1.0)
        self.assertEqual(report["stale_reads"], 0)
        for block in report["operations"].values():
            self.assertEqual(block["samples"], 2)
            self.assertTrue(block["within_budget"])
            self.assertLessEqual(block["p50_ms"], block["p95_ms"])
        self.assertEqual(report["operations"]["case_detail"]["p95_ms"], 120.0)
        self.assertEqual(report["observed"]["concurrency"], 2)
        self.assertEqual(report["targets"]["availability"], 0.999)
        self.assertIn("stale", report["notes"][1].lower())

    def test_a_safety_defect_blocks_release_whatever_the_percentages_say(self):
        window = self.green_window()
        defect = reliability.record_defect(
            self.store, self.admin, window["window_id"],
            severity="SAFETY_RELEVANT",
            summary="Hold was not visible to the reviewer (fictional)")
        self.assertTrue(defect["release_blocked"])
        open_report = reliability.get_window(self.store, self.admin,
                                             window["window_id"])
        self.assertTrue(open_report["release_blocked"])
        self.assertEqual(open_report["verdict"], "BLOCKED")
        report = self.close(window)
        self.assertEqual(report["availability"], 1.0)
        self.assertEqual(report["verdict"], "BLOCKED")
        self.assertEqual(report["blocking_reasons"], ["SAFETY_RELEVANT_DEFECT"])
        self.assertEqual(report["defects"]["safety_relevant"], 1)
        self.assertEqual(report["next_actions"],
                         ["CLEAR_SAFETY_DEFECT_BEFORE_RELEASE"])
        status = reliability.status(self.store, self.admin, project_id=self.pid)
        self.assertTrue(status["release_blocked"])
        self.assertIn("SAFETY_RELEVANT_DEFECT", status["blocking_reasons"])

    def test_a_non_safety_defect_is_recorded_without_blocking(self):
        window = self.green_window()
        reliability.record_defect(
            self.store, self.admin, window["window_id"], severity="NON_SAFETY",
            summary="Cosmetic misalignment in the export footer (fictional)")
        with self.assertRaises(ApiError) as ctx:
            reliability.record_defect(
                self.store, self.admin, window["window_id"],
                severity="CATASTROPHIC", summary="x")
        self.assertEqual(ctx.exception.code, "DEFECT_SEVERITY_UNKNOWN")
        with self.assertRaises(ApiError) as ctx:
            reliability.record_defect(
                self.store, self.admin, window["window_id"],
                severity="NON_SAFETY", summary="   ")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        report = self.close(window)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["defects"]["non_safety"], 1)
        self.assertEqual(report["defects"]["safety_relevant"], 0)

    def test_too_little_evidence_is_not_a_pass(self):
        window = self.open()
        reliability.record_samples(self.store, self.admin, window["window_id"],
                                   [read_sample(10.0), write_sample(20.0)])
        report = self.close(window)
        self.assertEqual(report["verdict"], "INSUFFICIENT_DATA")
        self.assertTrue(report["release_blocked"])
        self.assertIn("SAMPLE_SIZE_BELOW_MINIMUM", report["blocking_reasons"])
        self.assertEqual(report["next_actions"], ["RECORD_MORE_SAMPLES"])

    def test_reads_without_writes_are_not_measured(self):
        window = self.open()
        reliability.record_samples(
            self.store, self.admin, window["window_id"],
            [read_sample(10.0, session_ref=f"W-{i:02d}") for i in range(1, 5)])
        report = self.close(window)
        self.assertEqual(report["verdict"], "INSUFFICIENT_DATA")
        self.assertIn("CORE_WRITE_NOT_MEASURED", report["blocking_reasons"])

    def test_latency_budgets_are_enforced_per_class(self):
        window = self.open()
        slow_reads = [read_sample(2500.0, session_ref=f"W-{i:02d}")
                      for i in range(1, 3)]
        slow_writes = [write_sample(3100.0, session_ref=f"W-{i:02d}")
                       for i in range(1, 3)]
        reliability.record_samples(self.store, self.admin, window["window_id"],
                                   slow_reads + slow_writes)
        report = self.close(window)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("READ_LATENCY_ABOVE_TARGET", report["blocking_reasons"])
        self.assertIn("WRITE_LATENCY_ABOVE_TARGET", report["blocking_reasons"])
        self.assertFalse(report["operations"]["case_detail"]["within_budget"])
        self.assertEqual(report["operations"]["case_detail"]["budget_ms"], 2000.0)
        self.assertEqual(report["operations"]["case_commit"]["budget_ms"], 3000.0)

    def test_a_short_run_does_not_claim_the_declared_duration(self):
        window = self.open(planned_minutes=1.0)
        reliability.record_samples(self.store, self.admin, window["window_id"], [
            read_sample(10.0, session_ref="W-01"),
            read_sample(10.0, session_ref="W-02"),
            write_sample(10.0, session_ref="W-01"),
            write_sample(10.0, session_ref="W-02"),
        ])
        report = self.close(window, actual_minutes=0.2)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("RUNTIME_BELOW_DECLARED", report["blocking_reasons"])
        self.assertEqual(report["observed_minutes"], 0.2)

    def test_closed_windows_are_final_and_observable(self):
        window = self.green_window()
        report = self.close(window)
        with self.assertRaises(ApiError) as ctx:
            self.close(window)
        self.assertEqual(ctx.exception.code, "WINDOW_NOT_OPEN")
        with self.assertRaises(ApiError) as ctx:
            reliability.record_samples(self.store, self.admin, window["window_id"],
                                       [write_sample(1.0)])
        self.assertEqual(ctx.exception.code, "WINDOW_CLOSED")
        fetched = reliability.get_window(self.store, self.admin,
                                         window["window_id"])
        self.assertEqual(fetched["verdict"], report["verdict"])
        self.assertEqual(fetched["sample_size"], 4)
        listed = reliability.list_windows(self.store, self.admin,
                                          project_id=self.pid)
        self.assertEqual(listed[0]["status"], "closed")
        events = self.store.q(
            "SELECT action FROM audit_events WHERE entity_type='reliability_window'"
            " ORDER BY seq")
        actions = [e["action"] for e in events]
        self.assertIn("AVAILABILITY_WINDOW_OPENED", actions)
        self.assertIn("AVAILABILITY_SAMPLES_RECORDED", actions)
        self.assertIn("AVAILABILITY_WINDOW_CLOSED", actions)


class TestReleaseGate(AvailabilityFixture):
    def test_no_measurement_blocks_the_release_gate(self):
        status = reliability.status(self.store, self.admin, project_id=self.pid)
        self.assertTrue(status["release_blocked"])
        self.assertEqual(status["blocking_reasons"], ["NO_CLOSED_MEASUREMENT"])
        self.assertEqual(status["next_actions"], ["RUN_MIXED_TEST"])
        self.assertIsNone(status["latest_closed"])

    def test_a_rehearsal_pass_is_not_the_pilot_evidence(self):
        window = self.green_window()
        self.close(window)
        status = reliability.status(self.store, self.admin, project_id=self.pid)
        latest = status["latest_closed"]
        self.assertEqual(latest["verdict"], "PASS")
        self.assertEqual(latest["sample_size"], 4)
        self.assertEqual(latest["operations"]["case_detail"]["p95_ms"], 120.0)
        self.assertFalse(latest["pilot_profile"])
        # The rehearsal passed its own profile, but PRD 11's target is the
        # pilot profile: the gate stays shut until that (or an accepted lesser
        # profile) exists.
        self.assertTrue(status["release_blocked"])
        self.assertEqual(status["blocking_reasons"], ["NO_PILOT_PROFILE_MEASUREMENT"])
        self.assertEqual(status["next_actions"], ["RUN_PILOT_PROFILE_TEST"])
        self.assertEqual(status["gate_basis"], "NO_PASSING_MEASUREMENT")

    def test_an_accepted_lesser_profile_opens_the_gate_with_its_basis(self):
        window = self.green_window()
        accepted = reliability.accept_profile(
            self.store, self.admin, window["window_id"],
            basis="Partner confirmed hosting, traffic and support assumptions "
                  "for the 2-session rehearsal (fictional)",
            confirmed_with="Pilot change board 29 (fictional)")
        self.assertEqual(accepted["basis"][:8], "Partner ")
        self.assertFalse(accepted["pilot_profile"])
        report = self.close(window)
        self.assertEqual(report["verdict"], "PASS")
        declared = report["declared_profile"]
        self.assertEqual(declared["profile_accepted"]["confirmed_with"],
                         "Pilot change board 29 (fictional)")
        self.assertTrue(any("lesser profile was accepted" in note
                            for note in report["notes"]))
        status = reliability.status(self.store, self.admin, project_id=self.pid)
        self.assertFalse(status["release_blocked"])
        self.assertEqual(status["gate_basis"], "ACCEPTED_PROFILE_PASS")
        self.assertTrue(status["latest_closed"]["profile_accepted"]["basis"])

    def test_profile_acceptance_rules(self):
        window = self.open()
        with self.assertRaises(ApiError) as ctx:
            reliability.accept_profile(self.store, self.admin,
                                       window["window_id"], basis="")
        self.assertEqual(ctx.exception.code, "MISSING_BASIS")
        weak = actor(self.store, FARAH, mfa=False)
        with self.assertRaises(ApiError) as ctx:
            reliability.accept_profile(self.store, weak, window["window_id"],
                                       basis="x")
        self.assertEqual(ctx.exception.code, "MFA_REQUIRED")
        reliability.accept_profile(self.store, self.admin, window["window_id"],
                                   basis="Rehearsal accepted (fictional)")
        reliability.record_samples(self.store, self.admin, window["window_id"], [
            read_sample(100.0, session_ref="W-01"),
            read_sample(100.0, session_ref="W-02"),
            write_sample(100.0, session_ref="W-01"),
            write_sample(100.0, session_ref="W-02"),
        ])
        report = self.close(window)
        self.assertEqual(report["verdict"], "PASS")
        with self.assertRaises(ApiError) as ctx:
            reliability.accept_profile(self.store, self.admin,
                                       window["window_id"], basis="late")
        self.assertEqual(ctx.exception.code, "WINDOW_NOT_OPEN")
        pilot = self.open(project_id=None, target_concurrency=50,
                          target_case_revisions=100000, planned_minutes=30)
        with self.assertRaises(ApiError) as ctx:
            reliability.accept_profile(self.store, self.admin,
                                       pilot["window_id"], basis="x")
        self.assertEqual(ctx.exception.code, "PROFILE_ACCEPTANCE_NOT_NEEDED")


class TestHarnessAndCorpus(AvailabilityFixture):
    def test_the_corpus_is_measurement_data_not_case_history(self):
        project = loadtest.measurement_project(self.store, self.admin)
        corpus = loadtest.build_corpus(self.store, self.admin,
                                       project_id=project["id"], revisions=40,
                                       batch_size=10)
        self.assertEqual(corpus["revisions"], 40)
        self.assertEqual(corpus["batches"], 4)
        self.assertTrue(corpus["corpus_ref"])
        again = loadtest.build_corpus(self.store, self.admin,
                                      project_id=project["id"], revisions=40,
                                      batch_size=10)
        self.assertEqual(again["created_revisions"], 0)
        self.assertEqual(again["revisions"], 40)
        row = self.store.q1("SELECT * FROM batches WHERE id=?",
                            (corpus["batch_ids"][0],))
        self.assertEqual(row["event_purpose"], loadtest.CORPUS_PURPOSE)
        events = self.store.q(
            "SELECT payload_json FROM audit_events "
            "WHERE action='MEASUREMENT_CORPUS_BUILT' ORDER BY seq")
        first = json.loads(events[0]["payload_json"])
        self.assertEqual(first["created_revisions"], 40)
        self.assertEqual(first["batches"], 4)
        last = json.loads(events[-1]["payload_json"])
        self.assertEqual(last["created_revisions"], 0)
        self.assertEqual(last["revisions"], 40)
        # A corpus case is a real case as far as reads are concerned.
        detail = reliability.read_case_detail(self.store, self.admin,
                                              corpus["batch_ids"][0])
        self.assertEqual(len(detail["batch"]["revisions"]), 10)

    def test_the_mixed_test_reports_percentiles_errors_and_sample_sizes(self):
        report = loadtest.run_measurement(
            self.store, self.admin, minutes=0.02, concurrency=3, revisions=40,
            write_ratio=0.25, file_workers=1, seed=11, min_samples=10,
            batch_size=10)
        self.assertEqual(report["status"], "closed")
        self.assertIn(report["verdict"],
                      {"PASS", "FAIL", "INSUFFICIENT_DATA"})
        self.assertGreater(report["sample_size"], 0)
        self.assertEqual(report["harness"]["failures"], 0)
        self.assertEqual(report["harness"]["ingest_failures"], [])
        self.assertEqual(report["observed"]["concurrency"], 3)
        self.assertGreaterEqual(report["corpus"]["revisions"], 40)
        self.assertGreater(report["file_io"]["blocks"], 0)
        self.assertEqual(report["file_io"]["file_workers"], 1)
        self.assertFalse(report["declared_profile"]["pilot_profile"])
        self.assertEqual(report["targets"]["availability"], 0.999)
        for name, block in report["operations"].items():
            self.assertGreater(block["samples"], 0, name)
            self.assertLessEqual(block["p50_ms"], block["p95_ms"])
            self.assertLessEqual(block["p95_ms"], block["p99_ms"])
            self.assertIsNotNone(block["budget_ms"])
        self.assertIn("case_detail", report["operations"])
        self.assertIn("case_commit", report["operations"])
        self.assertEqual(report["stale_reads"], 0)
        self.assertEqual(report["errors"], 0)


if __name__ == "__main__":
    unittest.main()
