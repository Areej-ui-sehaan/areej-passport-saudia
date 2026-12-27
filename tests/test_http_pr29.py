"""PR-29 availability HTTP contract (PRD 11).

The surface is a declaration, an ingestion point, a defect log, a computed
report and the release gate.  The asserted behaviour is that a stale read is
reported as stale (never as a success), that a safety-relevant defect blocks
release over HTTP exactly as it does in the service, and that nothing about the
measurement can be recorded without MFA.
"""
from __future__ import annotations

import unittest

from app.seed import FARAH
from tests.test_http_pr24 import Pr24HttpFixture


def read_sample(latency, *, served=10, head=10, session_ref="W-01",
                operation="case_detail", outcome="OK"):
    return {"operation": operation, "session_ref": session_ref,
            "latency_ms": latency, "outcome": outcome,
            "served_seq": served, "head_seq": head}


def write_sample(latency, *, session_ref="W-01", outcome="OK"):
    return {"operation": "case_commit", "session_ref": session_ref,
            "latency_ms": latency, "outcome": outcome}


class Pr29HttpFixture(Pr24HttpFixture):
    def setUp(self):
        super().setUp()
        self.batch_id = self.store.q1(
            "SELECT id FROM batches WHERE project_id=? ORDER BY id",
            (self.pid,))["id"]

    def open_window(self, **body):
        body.setdefault("project_id", self.pid)
        body.setdefault("target_concurrency", 2)
        body.setdefault("target_case_revisions", 0)
        body.setdefault("write_ratio", 0.5)
        body.setdefault("planned_minutes", 0.01)
        body.setdefault("min_samples", 4)
        return self.call("POST", "/v1/reliability/windows", body,
                         token=self.records_tok)

    def green_samples(self, window_id):
        return self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [read_sample(100.0, session_ref="W-01"),
                         read_sample(120.0, session_ref="W-02"),
                         write_sample(150.0, session_ref="W-01"),
                         write_sample(180.0, session_ref="W-02")]},
            token=self.records_tok)


class TestWindowOverHttp(Pr29HttpFixture):
    def test_health_release_marker_is_pr_29(self):
        status, body = self.call("GET", "/health")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["release"], "pr-31")

    def test_declare_measure_record_and_close(self):
        status, window = self.open_window()
        self.assertEqual(status, 201, window)
        self.assertEqual(window["status"], "open")
        self.assertFalse(window["declared_profile"]["pilot_profile"])
        self.assertEqual(window["targets"]["availability"], 0.999)
        window_id = window["window_id"]

        status, recorded = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [read_sample(100.0, served=10, head=10,
                                     session_ref="W-01"),
                         read_sample(110.0, served=10, head=11,
                                     session_ref="W-02"),
                         write_sample(120.0, session_ref="W-01"),
                         write_sample(130.0, session_ref="W-02")]},
            token=self.records_tok)
        self.assertEqual(status, 201, recorded)
        self.assertEqual(recorded["recorded"], 4)
        self.assertEqual(recorded["stale_reads"], 1)

        status, closed = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/close",
            {"actual_minutes": 0.01}, token=self.records_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["sample_size"], 4)
        self.assertEqual(closed["successes"], 3)
        self.assertEqual(closed["stale_reads"], 1)
        self.assertEqual(closed["availability"], 0.75)
        self.assertEqual(closed["verdict"], "FAIL")
        self.assertTrue(closed["release_blocked"])
        self.assertIn("AVAILABILITY_BELOW_TARGET", closed["blocking_reasons"])

        status, fetched = self.call(
            "GET", f"/v1/reliability/windows/{window_id}", token=self.records_tok)
        self.assertEqual(status, 200, fetched)
        self.assertEqual(fetched["verdict"], "FAIL")

        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [write_sample(10.0)]}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "WINDOW_CLOSED")
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/close", {},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "WINDOW_NOT_OPEN")

        status, gate = self.call("GET", "/v1/reliability/status", token=self.records_tok)
        self.assertEqual(status, 200, gate)
        self.assertTrue(gate["release_blocked"])
        self.assertEqual(gate["latest_closed"]["verdict"], "FAIL")
        self.assertEqual(gate["latest_closed"]["stale_reads"], 1)

    def test_the_pilot_profile_is_declared_not_assumed(self):
        status, window = self.call(
            "POST", "/v1/reliability/windows",
            {"project_id": self.pid, "target_concurrency": 50,
             "target_case_revisions": 100000, "write_ratio": 0.10,
             "file_workers": 4, "planned_minutes": 30},
            token=self.records_tok)
        self.assertEqual(status, 201, window)
        self.assertTrue(window["declared_profile"]["pilot_profile"])
        self.assertEqual(window["declared_profile"]["target_concurrency"], 50)
        status, body = self.call(
            "POST", "/v1/reliability/windows", {"project_id": self.pid},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "WINDOW_ALREADY_OPEN")
        status, closed = self.call(
            "POST", f"/v1/reliability/windows/{window['window_id']}/close", {},
            token=self.records_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["verdict"], "INSUFFICIENT_DATA")
        self.assertIn("SAMPLE_SIZE_BELOW_MINIMUM", closed["blocking_reasons"])

    def test_a_rehearsal_pass_needs_a_recorded_profile_acceptance(self):
        status, window = self.open_window()
        self.assertEqual(status, 201, window)
        status, recorded = self.green_samples(window["window_id"])
        self.assertEqual(status, 201, recorded)
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window['window_id']}/accept-profile",
            {"basis": ""}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")
        status, accepted = self.call(
            "POST", f"/v1/reliability/windows/{window['window_id']}/accept-profile",
            {"basis": "Partner confirmed hosting and support assumptions for the "
                      "2-session rehearsal (fictional)",
             "confirmed_with": "Pilot change board 29 (fictional)"},
            token=self.records_tok)
        self.assertEqual(status, 201, accepted)
        self.assertEqual(accepted["confirmed_with"], "Pilot change board 29 (fictional)")
        status, closed = self.call(
            "POST", f"/v1/reliability/windows/{window['window_id']}/close",
            {"actual_minutes": 0.01}, token=self.records_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["verdict"], "PASS")
        self.assertEqual(closed["operations"]["case_detail"]["samples"], 2)
        self.assertEqual(closed["operations"]["case_detail"]["budget_ms"], 2000.0)
        self.assertEqual(
            closed["declared_profile"]["profile_accepted"]["confirmed_with"],
            "Pilot change board 29 (fictional)")
        status, gate = self.call("GET", "/v1/reliability/status", token=self.records_tok)
        self.assertEqual(status, 200, gate)
        self.assertFalse(gate["release_blocked"])
        self.assertEqual(gate["gate_basis"], "ACCEPTED_PROFILE_PASS")
        self.assertEqual(gate["latest_closed"]["verdict"], "PASS")
        status, listed = self.call(
            "GET", f"/v1/reliability/windows?project_id={self.pid}",
            token=self.records_tok)
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["items"][0]["status"], "closed")

    def test_a_rehearsal_pass_alone_leaves_the_gate_shut(self):
        status, window = self.open_window()
        window_id = window["window_id"]
        status, recorded = self.green_samples(window_id)
        self.assertEqual(status, 201, recorded)
        status, closed = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/close",
            {"actual_minutes": 0.01}, token=self.records_tok)
        self.assertEqual(closed["verdict"], "PASS")
        status, gate = self.call("GET", "/v1/reliability/status", token=self.records_tok)
        self.assertEqual(status, 200, gate)
        self.assertTrue(gate["release_blocked"])
        self.assertEqual(gate["blocking_reasons"], ["NO_PILOT_PROFILE_MEASUREMENT"])
        self.assertEqual(gate["next_actions"], ["RUN_PILOT_PROFILE_TEST"])
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/accept-profile",
            {"basis": "too late"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "WINDOW_NOT_OPEN")


class TestSampleRefusalsOverHttp(Pr29HttpFixture):
    def test_unverifiable_and_excluded_samples_are_refused(self):
        status, window = self.open_window()
        self.assertEqual(status, 201, window)
        window_id = window["window_id"]
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [{"operation": "case_detail", "session_ref": "W-01",
                          "latency_ms": 10, "outcome": "OK"}]},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "FRESHNESS_UNRECORDED")
        self.assertEqual(body["next_actions"], ["SEND_SERVED_SEQ_AND_HEAD_SEQ"])
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [{"operation": "signing_complete", "session_ref": "W-01",
                          "latency_ms": 900, "outcome": "OK"}]},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "NOT_A_CORE_OPERATION")
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [{"operation": "mystery", "session_ref": "W-01",
                          "latency_ms": 1, "outcome": "OK"}]},
            token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "OPERATION_UNKNOWN")

    def test_defect_severity_is_closed(self):
        status, window = self.open_window()
        window_id = window["window_id"]
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/defects",
            {"severity": "SAFETY_RELEVANT", "summary": "Hold not visible"},
            token=self.records_tok)
        self.assertEqual(status, 201, body)
        self.assertTrue(body["release_blocked"])
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/defects",
            {"severity": "MILD", "summary": "x"}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "DEFECT_SEVERITY_UNKNOWN")
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/defects",
            {"severity": "SAFETY_RELEVANT", "summary": ""}, token=self.records_tok)
        self.assertEqual(status, 422, body)
        self.assertEqual(body["code"], "MISSING_BASIS")


class TestSafetyDefectBlocksReleaseOverHttp(Pr29HttpFixture):
    def test_percentages_do_not_override_a_safety_defect(self):
        status, window = self.open_window()
        window_id = window["window_id"]
        status, recorded = self.green_samples(window_id)
        self.assertEqual(status, 201, recorded)
        status, defect = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/defects",
            {"severity": "SAFETY_RELEVANT",
             "summary": "Protective hold was not shown before a signing "
                        "challenge (fictional)",
             "reference": "OPS-29-1 (fictional)"}, token=self.records_tok)
        self.assertEqual(status, 201, defect)
        status, body = self.call(
            "GET", f"/v1/reliability/windows/{window_id}", token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["release_blocked"])
        self.assertEqual(body["verdict"], "BLOCKED")
        status, closed = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/close",
            {"actual_minutes": 0.01}, token=self.records_tok)
        self.assertEqual(status, 200, closed)
        self.assertEqual(closed["availability"], 1.0)
        self.assertEqual(closed["verdict"], "BLOCKED")
        self.assertEqual(closed["blocking_reasons"], ["SAFETY_RELEVANT_DEFECT"])
        self.assertEqual(closed["defects"]["items"][0]["reference"],
                         "OPS-29-1 (fictional)")
        status, gate = self.call("GET", "/v1/reliability/status", token=self.records_tok)
        self.assertTrue(gate["release_blocked"])
        self.assertIn("SAFETY_RELEVANT_DEFECT", gate["blocking_reasons"])


class TestMeasurementNeedsMfa(Pr29HttpFixture):
    def test_weak_session_cannot_declare_or_record(self):
        weak = self.dev_token(FARAH, "ORG-EPC-DEMO", mfa=False)
        status, body = self.call("POST", "/v1/reliability/windows",
                                 {"project_id": self.pid}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")
        status, window = self.open_window()
        window_id = window["window_id"]
        status, body = self.call(
            "POST", f"/v1/reliability/windows/{window_id}/samples",
            {"samples": [write_sample(10.0)]}, token=weak)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["code"], "MFA_REQUIRED")


class TestLiveReadOverHttp(Pr29HttpFixture):
    def test_case_detail_states_the_watermark_it_was_served_at(self):
        status, body = self.call("GET", f"/v1/batches/{self.batch_id}/live",
                                 token=self.records_tok)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["batch"]["id"], self.batch_id)
        freshness = body["freshness"]
        self.assertEqual(freshness["state"], "LIVE")
        self.assertEqual(freshness["served_seq"], freshness["head_seq"])
        self.assertEqual(freshness["stale_after_seconds"], 30)
        self.assertTrue(freshness["confirmed_at"])
        self.assertEqual(freshness["source"], "primary")
        # The live read is the same case document the plain route returns.
        status, plain = self.call("GET", f"/v1/batches/{self.batch_id}",
                                  token=self.records_tok)
        self.assertEqual(status, 200, plain)
        self.assertEqual(plain["id"], body["batch"]["id"])


if __name__ == "__main__":
    unittest.main()
