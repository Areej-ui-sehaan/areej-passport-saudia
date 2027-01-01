"""PR-71: the replay, run on the same redacted case (Delivery Plan §04).

§04's instruction is one sentence — *ask the incumbent team to perform the same disputed-case
replay before claiming a capability gap* — followed by the test that decides what the answer
means: **one day of configuration**. If the incumbent reproduces the workflow and the export
within it, the plan says to licence a connector or an evidence verification service rather than
fund a replacement platform.

These tests concentrate on the ways a replay gets talked into a verdict it did not reach: a task
set chosen at the replay, a result reported by the incumbent instead of observed, a task nobody
attempted, effort never measured, or a disposition edited after the fact. Each of those has a
name here, and none of them can move the workflow gap off *unproven* — except an observed,
complete replay in which the incumbent failed to reproduce the workflow.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest

from app import RELEASE, alternatives, replays
from app.errors import ApiError
from app.seed import FARAH, MEERA, NIKHIL
from tests.support import actor, seeded_store
from tests.test_http_api import HttpFixture

CASE = dict(case_ref="RB-CASE-1 (fictional)",
            case_basis="Site names, quantities and contract terms redacted (fictional)",
            replayed_on="2026-12-20")

TASKS = ("OPERATIVE_INSTRUMENT_AFTER_AMENDMENT", "INDEPENDENT_EXPORT", "SIGNATORY_HISTORY")


class ReplayFixture(unittest.TestCase):
    def setUp(self):
        self.store = seeded_store()
        self.admin = actor(self.store, FARAH)      # alternative_register + gap_replay
        self.outsider = actor(self.store, MEERA)   # another organisation
        self.signatory = actor(self.store, NIKHIL)  # same org, no gap_replay

    # ---------------------------------------------------------------- register --
    def alternative(self, ref=None, label="State portal (fictional)"):
        if ref is None:
            self.refs = getattr(self, "refs", 0) + 1
            ref = f"ALT-{self.refs}"
        return alternatives.record_alternative(
            self.store, self.admin, alternative_ref=ref, label=label,
            kind="STATUTORY_PORTAL", publisher="Board (fictional)",
            title="Workflow page (fictional)", retrieved_at="2026-12-20",
            establishes="An application can be filed and returned.",
            does_not_establish="That the returned copy is the operative revision.",
            demonstration="Play the same redacted case.")

    def ask(self, alternative, task, response="OFFERED"):
        out = alternatives.ask_for_demonstration(
            self.store, self.admin, alternative["id"], task=task,
            asked_of="Portal vendor (fictional)")
        ask_id = out["demonstrations"][-1]["id"]
        if response == "OFFERED":
            alternatives.record_response(self.store, self.admin, alternative["id"], ask_id,
                                         response="OFFERED")
        elif response == "REFUSED":
            alternatives.record_response(self.store, self.admin, alternative["id"], ask_id,
                                         response="REFUSED",
                                         basis_ref="No access (fictional)")
        return out

    def agreed(self, tasks=TASKS, ref=None):
        """An alternative with the given demonstrations agreed and nothing replayed yet."""
        alternative = self.alternative(ref=ref,
                                       label=f"{(ref or 'portal')} (fictional)")
        for task in tasks:
            self.ask(alternative, task)
        return alternatives.get_alternative(self.store, self.admin, alternative["id"])

    def open(self, alternative=None, **kw):
        alternative = alternative or self.agreed()
        body = dict(CASE)
        body.update(kw)
        return replays.open_replay(self.store, self.admin, alternative["id"], **body)

    def answer(self, replay, result="REPRODUCED", observed="OBSERVED", task=None,
               basis_ref="Export shown on the call (fictional)"):
        return replays.record_task_result(
            self.store, self.admin, replay["id"],
            task=task or replay["tasks"][0]["task"], result=result, observed=observed,
            basis_ref=basis_ref)

    def measure(self, replay, **kw):
        body = dict(incumbent_minutes=90, our_minutes=45, incumbent_setup_minutes=90,
                    incumbent_source="OBSERVED")
        body.update(kw)
        return replays.record_effort(self.store, self.admin, replay["id"], **body)

    def finished(self, results=None, **effort):
        """A closed replay; `results` maps task -> (result, observed)."""
        replay = self.open()
        plan = results or {task: ("REPRODUCED", "OBSERVED") for task in TASKS}
        for task, (result, observed) in plan.items():
            replay = self.answer(replay, result=result, observed=observed, task=task)
        self.measure(replay, **effort)
        return replays.close_replay(self.store, self.admin, replay["id"])


class TestTheReplayOpensOnTheSameCase(ReplayFixture):
    def test_a_replay_plays_the_demonstrations_that_were_agreed(self):
        replay = self.open()
        self.assertEqual([task["task"] for task in replay["tasks"]], list(TASKS))
        self.assertEqual(replay["case"]["case_ref"], CASE["case_ref"])
        self.assertEqual(replay["case"]["case_basis"], CASE["case_basis"])
        self.assertEqual(replay["state"], "OPEN")
        self.assertEqual(replay["disposition"], "NOT_RUN")
        self.assertTrue(all(task["result"] is None for task in replay["tasks"]))

    def test_a_demo_that_was_asked_and_refused_is_not_played(self):
        alternative = self.agreed(tasks=("INDEPENDENT_EXPORT",))
        self.ask(alternative, "SIGNATORY_HISTORY", response="REFUSED")
        replay = self.open(alternative)
        self.assertEqual([task["task"] for task in replay["tasks"]], ["INDEPENDENT_EXPORT"])

    def test_nothing_asked_means_nothing_to_replay(self):
        alternative = self.alternative()
        with self.assertRaises(ApiError) as caught:
            self.open(alternative)
        self.assertEqual(caught.exception.code, "REPLAY_NEEDS_A_DEMONSTRATION_ASKED")
        self.assertEqual(caught.exception.next_actions, ["ASK_FOR_THE_DEMONSTRATION"])

    def test_a_refused_demonstration_is_an_answer_not_a_replay(self):
        alternative = self.alternative()
        self.ask(alternative, "INDEPENDENT_EXPORT", response="REFUSED")
        with self.assertRaises(ApiError) as caught:
            replays.open_replay(self.store, self.admin, alternative["id"], **CASE)
        self.assertEqual(caught.exception.code, "REPLAY_NEEDS_AN_OFFERED_DEMONSTRATION")

    def test_the_task_set_cannot_be_chosen_at_the_replay(self):
        alternative = self.agreed()
        with self.assertRaises(ApiError) as caught:
            replays.open_replay(self.store, self.admin, alternative["id"],
                                extra={"tasks": ["INDEPENDENT_EXPORT"]}, **CASE)
        self.assertEqual(caught.exception.code, "REPLAY_TASKS_CHOSEN_BY_THE_VENDOR")
        self.assertEqual(set(caught.exception.extra["offered"]), set(TASKS))

    def test_the_case_and_what_was_redacted_are_both_required(self):
        alternative = self.agreed()
        for field in ("case_ref", "case_basis"):
            body = dict(CASE)
            body[field] = ""
            with self.assertRaises(ApiError) as caught:
                replays.open_replay(self.store, self.admin, alternative["id"], **body)
            self.assertEqual(caught.exception.code, "MISSING_BASIS")
            self.assertIn(field, caught.exception.extra["missing_field"])

    def test_a_replay_cannot_carry_its_own_verdict(self):
        alternative = self.agreed()
        with self.assertRaises(ApiError) as caught:
            replays.open_replay(self.store, self.admin, alternative["id"],
                                extra={"gap_established": True}, **CASE)
        self.assertEqual(caught.exception.code, "REPLAY_CANNOT_CARRY_A_VERDICT")

    def test_another_organisations_alternative_is_concealed(self):
        alternative = self.agreed()
        with self.assertRaises(ApiError) as caught:
            replays.open_replay(self.store, self.outsider, alternative["id"], **CASE)
        self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_a_role_without_the_action_is_refused(self):
        alternative = self.agreed()
        with self.assertRaises(ApiError) as caught:
            replays.open_replay(self.store, self.signatory, alternative["id"], **CASE)
        self.assertEqual(caught.exception.code, "OUT_OF_SCOPE")

    def test_opening_is_audited(self):
        replay = self.open()
        row = self.store.q1("SELECT * FROM audit_events WHERE action='REPLAY_OPENED' AND "
                            "entity_id=?", (replay["id"],))
        self.assertIsNotNone(row)
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["case_ref"], CASE["case_ref"])
        self.assertEqual(sorted(payload["tasks"]), sorted(TASKS))


class TestRecordingWhatHappened(ReplayFixture):
    def test_a_result_carries_its_artefact_and_its_observer(self):
        replay = self.answer(self.open())
        task = replay["tasks"][0]
        self.assertEqual((task["result"], task["observed"]), ("REPRODUCED", "OBSERVED"))
        self.assertIn("Export shown", task["basis_ref"])
        self.assertEqual(replay["counts"]["reproduced"], 1)
        self.assertEqual(replay["counts"]["recorded"], 1)

    def test_a_result_must_be_one_of_the_three(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            self.answer(replay, result="PARTIAL")
        self.assertEqual(caught.exception.code, "RESULT_NOT_RECOGNISED")
        self.assertEqual(set(caught.exception.extra["allowed"]), set(replays.RESULTS))

    def test_an_observer_must_be_observed_or_reported(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            self.answer(replay, observed="HEARD_ABOUT_IT")
        self.assertEqual(caught.exception.code, "OBSERVER_NOT_RECOGNISED")

    def test_a_result_without_an_artefact_is_refused(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            self.answer(replay, basis_ref="")
        self.assertEqual(caught.exception.code, "MISSING_BASIS")

    def test_a_task_that_is_not_on_this_replay_is_refused(self):
        replay = self.answer(self.open())
        with self.assertRaises(ApiError) as caught:
            self.answer(replay, task="EXACT_CONSIGNMENT_RECEIPT")
        self.assertEqual(caught.exception.code, "TASK_NOT_ON_THIS_REPLAY")
        self.assertEqual(set(caught.exception.extra["tasks_on_this_replay"]), set(TASKS))

    def test_a_result_is_recorded_once(self):
        replay = self.answer(self.open())
        with self.assertRaises(ApiError) as caught:
            self.answer(replay)
        self.assertEqual(caught.exception.code, "REPLAY_TASK_ALREADY_RECORDED")

    def test_a_result_cannot_be_a_verdict(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            replays.record_task_result(
                self.store, self.admin, replay["id"], task=replay["tasks"][0]["task"],
                result="REPRODUCED", observed="OBSERVED", basis_ref="x",
                extra={"verdict": "no gap"})
        self.assertEqual(caught.exception.code, "REPLAY_CANNOT_CARRY_A_VERDICT")


class TestTheEffortIsMeasured(ReplayFixture):
    def test_both_sides_and_the_setup_are_measured(self):
        replay = self.measure(self.open(), incumbent_minutes=75, our_minutes=40,
                              incumbent_setup_minutes=200)
        self.assertEqual(replay["effort"]["incumbent_minutes"], 75)
        self.assertEqual(replay["effort"]["our_minutes"], 40)
        self.assertEqual(replay["effort"]["incumbent_setup_minutes"], 200)
        self.assertTrue(replay["effort"]["self_reported"] is False)

    def test_an_unmeasured_replay_is_refused(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            replays.record_effort(self.store, self.admin, replay["id"],
                                  incumbent_minutes=None, our_minutes=10,
                                  incumbent_setup_minutes=10,
                                  incumbent_source="OBSERVED")
        self.assertEqual(caught.exception.code, "REPLAY_WITHOUT_MEASURED_EFFORT")
        self.assertEqual(caught.exception.extra["missing_field"], "incumbent_minutes")

    def test_effort_has_to_be_a_number_of_minutes(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            replays.record_effort(self.store, self.admin, replay["id"],
                                  incumbent_minutes="a while", our_minutes=10,
                                  incumbent_setup_minutes=10,
                                  incumbent_source="OBSERVED")
        self.assertEqual(caught.exception.code, "EFFORT_NOT_A_MEASUREMENT")

    def test_the_incumbent_source_is_observed_or_reported(self):
        replay = self.open()
        with self.assertRaises(ApiError) as caught:
            self.measure(replay, incumbent_source="PROBABLY")
        self.assertEqual(caught.exception.code, "OBSERVER_NOT_RECOGNISED")

    def test_effort_cannot_be_changed_after_the_replay_closes(self):
        replay = self.finished()
        with self.assertRaises(ApiError) as caught:
            self.measure(replay)
        self.assertEqual(caught.exception.code, "REPLAY_ALREADY_CLOSED")


class TestClosingTheReplay(ReplayFixture):
    def test_every_task_must_be_answered(self):
        replay = self.answer(self.open())
        self.measure(replay)
        with self.assertRaises(ApiError) as caught:
            replays.close_replay(self.store, self.admin, replay["id"])
        self.assertEqual(caught.exception.code, "REPLAY_NEEDS_EVERY_TASK_RECORDED")
        self.assertEqual(set(caught.exception.extra["tasks"]),
                         set(TASKS) - {replay["tasks"][0]["task"]})

    def test_effort_must_be_measured_before_closing(self):
        replay = self.open()
        for task in TASKS:
            replay = self.answer(replay, task=task)
        with self.assertRaises(ApiError) as caught:
            replays.close_replay(self.store, self.admin, replay["id"])
        self.assertEqual(caught.exception.code, "REPLAY_WITHOUT_MEASURED_EFFORT")

    def test_a_closed_replay_cannot_be_closed_twice_or_reopened(self):
        replay = self.finished()
        with self.assertRaises(ApiError) as caught:
            replays.close_replay(self.store, self.admin, replay["id"])
        self.assertEqual(caught.exception.code, "REPLAY_ALREADY_CLOSED")
        with self.assertRaises(ApiError) as caught:
            self.answer(replay, task=TASKS[0], result="NOT_REPRODUCED")
        self.assertEqual(caught.exception.code, "REPLAY_ALREADY_CLOSED")


class TestTheDisposition(ReplayFixture):
    """§04's one-day test, and the four ways a replay says "not proven" instead."""

    def test_reproduced_within_one_day_is_a_connector_or_a_verification_service(self):
        replay = self.finished(incumbent_setup_minutes=replays.ONE_DAY_MINUTES)
        self.assertEqual(replay["disposition"], "CONNECTOR_OR_VERIFIER_FIRST")
        self.assertFalse(replay["gap_established"])
        self.assertEqual(replay["workflow_gap"], "UNPROVEN")
        self.assertEqual(replay["reasons"][0]["code"], "INCUMBENT_REPRODUCED_WITHIN_ONE_DAY")
        self.assertTrue(replay["one_day_test"]["within_one_day"])
        self.assertEqual(replay["next_action"],
                         "LICENCE_A_CONNECTOR_OR_VERIFICATION_SERVICE")

    def test_reproduced_slower_than_one_day_is_a_slow_incumbent_not_a_gap(self):
        replay = self.finished(incumbent_setup_minutes=replays.ONE_DAY_MINUTES + 120)
        self.assertEqual(replay["disposition"], "GAP_UNPROVEN")
        self.assertEqual(replay["reasons"][0]["code"],
                         "INCUMBENT_REPRODUCED_AFTER_MORE_THAN_ONE_DAY")
        self.assertFalse(replay["gap_established"])

    def test_an_observed_failure_is_the_only_thing_that_supports_a_gap(self):
        replay = self.finished(results={
            TASKS[0]: ("REPRODUCED", "OBSERVED"),
            TASKS[1]: ("NOT_REPRODUCED", "OBSERVED"),
            TASKS[2]: ("REPRODUCED", "OBSERVED")})
        self.assertEqual(replay["disposition"], "GAP_SUPPORTS_THE_PLATFORM")
        self.assertTrue(replay["gap_established"])
        self.assertEqual(replay["workflow_gap"], "SUPPORTED_BY_THIS_REPLAY")
        self.assertEqual(replay["reasons"][0]["tasks"], [TASKS[1]])
        self.assertEqual(replay["next_action"], "CONTINUE_THE_PILOT")

    def test_a_self_reported_failure_settles_nothing(self):
        replay = self.finished(results={task: ("NOT_REPRODUCED", "SELF_REPORTED")
                                        for task in TASKS})
        self.assertEqual(replay["disposition"], "GAP_UNPROVEN")
        self.assertEqual(replay["reasons"][0]["code"],
                         "SELF_REPORTED_RESULT_CANNOT_SETTLE_A_GAP")
        self.assertFalse(replay["gap_established"])

    def test_one_self_reported_result_among_observed_ones_still_settles_nothing(self):
        replay = self.finished(results={
            TASKS[0]: ("NOT_REPRODUCED", "OBSERVED"),
            TASKS[1]: ("NOT_REPRODUCED", "SELF_REPORTED"),
            TASKS[2]: ("REPRODUCED", "OBSERVED")})
        self.assertEqual(replay["disposition"], "GAP_UNPROVEN")
        self.assertEqual(replay["reasons"][0]["tasks"], [TASKS[1]])

    def test_an_unattempted_task_makes_the_replay_partial(self):
        replay = self.finished(results={
            TASKS[0]: ("REPRODUCED", "OBSERVED"),
            TASKS[1]: ("NOT_ATTEMPTED", "OBSERVED"),
            TASKS[2]: ("REPRODUCED", "OBSERVED")})
        self.assertEqual(replay["disposition"], "GAP_UNPROVEN")
        self.assertEqual(replay["reasons"][0]["code"], "TASKS_NOT_ATTEMPTED")
        self.assertEqual(replay["counts"]["not_attempted"], 1)

    def test_no_disposition_resolves_the_four_unresolved_items(self):
        for results, effort in (
                (None, {"incumbent_setup_minutes": 60}),
                (None, {"incumbent_setup_minutes": 900}),
                ({TASKS[0]: ("NOT_REPRODUCED", "OBSERVED"),
                  TASKS[1]: ("REPRODUCED", "OBSERVED"),
                  TASKS[2]: ("REPRODUCED", "OBSERVED")}, {}),
                ({task: ("NOT_REPRODUCED", "SELF_REPORTED") for task in TASKS}, {})):
            replay = self.finished(results=results, **effort)
            self.assertEqual(set(replay["unresolved"].values()), {"UNRESOLVED"}, replay)
            self.assertEqual(set(replay["unresolved"]), set(replays.UNRESOLVED_ITEMS))

    def test_the_report_says_what_it_does_not_show(self):
        replay = self.finished()
        self.assertFalse(replay["decides"])
        self.assertTrue(replay["not_a_purchase_recommendation"])
        limits = " ".join(replay["does_not_show"])
        self.assertIn("feature absence", limits)
        self.assertIn("category uniqueness", limits)
        self.assertIn("willingness to pay", limits)
        self.assertIn("one day", replay["one_day_test"]["basis"])

    def test_an_open_replay_establishes_nothing(self):
        replay = self.answer(self.open())
        self.assertEqual(replay["disposition"], "NOT_RUN")
        self.assertEqual(replay["reasons"][0]["code"], "REPLAY_NOT_CLOSED")
        self.assertFalse(replay["gap_established"])
        self.assertEqual(replay["next_action"], "FINISH_THE_REPLAY")


class TestTheRegisterKnowsTheReplay(ReplayFixture):
    def test_the_register_points_at_the_replay_and_stops_asking(self):
        alternative = self.agreed()
        before = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(before["next_action"], "RECORD_THE_REPLAY_AGAINST_THE_CASE")
        self.assertIsNone(before["replay"])
        self.open(alternative)
        after = alternatives.get_alternative(self.store, self.admin, alternative["id"])
        self.assertEqual(after["next_action"], "READ_THE_REPLAY")
        self.assertEqual(after["replay"]["state"], "OPEN")
        self.assertEqual(len(after["replays"]), 1)

    def test_the_summary_counts_replays_by_disposition(self):
        self.finished()
        out = alternatives.summary(self.store, self.admin)
        self.assertEqual(out["replays_recorded"], 1)
        self.assertEqual(out["replays_by_disposition"]["CONNECTOR_OR_VERIFIER_FIRST"], 1)
        self.assertEqual(out["gap_established"], 0)

    def test_two_alternatives_can_be_replayed_on_the_same_case(self):
        first = self.agreed(ref="PORTAL-1")
        second = self.agreed(ref="DRIVE-1")
        one = self.open(first)
        other = self.open(second)
        self.assertEqual(one["case"]["case_ref"], other["case"]["case_ref"])
        listed = replays.list_replays(self.store, self.admin)
        self.assertEqual(listed["count"], 2)
        self.assertEqual(listed["by_disposition"]["NOT_RUN"], 2)


class TestTheReplayOverHttp(HttpFixture):
    def setUp(self):
        super().setUp()
        self.token = self.dev_token(FARAH, "ORG-EPC-DEMO")

    def agreed_alternative(self):
        status, alt = self.call("POST", "/v1/alternatives", {
            "alternative_ref": "PORTAL-1", "label": "State portal (fictional)",
            "kind": "STATUTORY_PORTAL", "publisher": "Board (fictional)",
            "title": "Workflow page (fictional)", "retrieved_at": "2026-12-20",
            "establishes": "An application can be filed.",
            "does_not_establish": "That the copy is operative.",
            "demonstration": "Play the same redacted case."}, token=self.token)
        self.assertEqual(status, 201, alt)
        for task in ("INDEPENDENT_EXPORT",):
            status, asked = self.call(
                "POST", f"/v1/alternatives/{alt['id']}/demonstrations",
                {"task": task, "asked_of": "Vendor (fictional)"}, token=self.token)
            self.assertEqual(status, 201, asked)
            ask_id = asked["demonstrations"][-1]["id"]
            self.call("POST", f"/v1/alternatives/{alt['id']}/demonstrations/{ask_id}/response",
                      {"response": "OFFERED"}, token=self.token)
        return alt

    def test_the_replay_round_trips_and_reports_its_disposition(self):
        alt = self.agreed_alternative()
        status, replay = self.call("POST", f"/v1/alternatives/{alt['id']}/replays", CASE,
                                   token=self.token)
        self.assertEqual(status, 201, replay)
        self.assertEqual([task["task"] for task in replay["tasks"]], ["INDEPENDENT_EXPORT"])
        status, recorded = self.call("POST", f"/v1/replays/{replay['id']}/tasks", {
            "task": "INDEPENDENT_EXPORT", "result": "REPRODUCED", "observed": "OBSERVED",
            "basis_ref": "Export shown (fictional)"}, token=self.token)
        self.assertEqual(status, 201, recorded)
        status, measured = self.call("POST", f"/v1/replays/{replay['id']}/effort", {
            "incumbent_minutes": 40, "our_minutes": 20, "incumbent_setup_minutes": 120,
            "incumbent_source": "OBSERVED"}, token=self.token)
        self.assertEqual(status, 200, measured)
        status, closed = self.call("POST", f"/v1/replays/{replay['id']}/close", {},
                                   token=self.token)
        self.assertEqual((status, closed["disposition"]), (200, "CONNECTOR_OR_VERIFIER_FIRST"))
        status, reported = self.call("GET", f"/v1/replays/{replay['id']}/report",
                                     token=self.token)
        self.assertEqual(status, 200)
        self.assertFalse(reported["gap_established"])
        self.assertEqual(reported["unresolved"]["willingness_to_pay"], "UNRESOLVED")

    def test_the_register_lists_the_replays(self):
        alt = self.agreed_alternative()
        self.call("POST", f"/v1/alternatives/{alt['id']}/replays", CASE, token=self.token)
        status, listed = self.call("GET", f"/v1/alternatives/{alt['id']}/replays",
                                   token=self.token)
        self.assertEqual((status, listed["count"]), (200, 1))

    def test_a_replay_needs_a_session_and_is_concealed_between_organisations(self):
        status, body = self.call("GET", "/v1/replays/RPL-NOPE")
        self.assertEqual((status, body["code"]), (401, "SESSION_EXPIRED"))
        alt = self.agreed_alternative()
        _, replay = self.call("POST", f"/v1/alternatives/{alt['id']}/replays", CASE,
                              token=self.token)
        outsider = self.dev_token(MEERA, "ORG-UTIL-DEMO")
        status, body = self.call("GET", f"/v1/replays/{replay['id']}", token=outsider)
        self.assertEqual((status, body["code"]), (404, "NOT_FOUND"))

    def test_health_reports_this_release(self):
        status, body = self.call("GET", "/health")
        self.assertEqual((status, body["release"]), (200, RELEASE))


class TestTheCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "replays.db")
        self.alternative = None

    def run_cli(self, *argv):
        args = [argv[0], "--db", self.db, *argv[1:]]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = replays._cli(args)
        return code, out.getvalue()

    def test_the_cli_opens_a_replay_and_reports_no_gap_yet(self):
        from app import alternatives as register
        from app.db import Store
        from app.seed import seed_demo
        store = Store(self.db)
        seed_demo(store)
        admin = actor(store, FARAH)
        alt = register.record_alternative(
            store, admin, alternative_ref="DRIVE-1", label="Shared drive (fictional)",
            kind="SHARED_PORTAL", publisher="Site team (fictional)",
            title="Returned application (fictional)", retrieved_at="2026-12-20",
            establishes="An application can be returned.",
            does_not_establish="That the copy is operative.",
            demonstration="Time retrieval by an outsider.")
        asked = register.ask_for_demonstration(store, admin, alt["id"],
                                              task="TIME_TO_FIND_OPERATIVE_REVISION",
                                              asked_of="Site team (fictional)")
        register.record_response(store, admin, alt["id"],
                                 asked["demonstrations"][0]["id"], response="OFFERED")
        code, text = self.run_cli("open", "--alternative", alt["id"],
                                 "--case-ref", "RB-CASE-1", "--case-basis", "redacted")
        self.assertEqual(code, 0, text)
        self.assertIn("NOT_RUN", text)
        self.assertIn("gap established: False", text)
        self.assertIn("TIME_TO_FIND_OPERATIVE_REVISION", text)

    def test_the_cli_refuses_a_replay_with_nothing_asked(self):
        from app import alternatives as register
        from app.db import Store
        from app.seed import seed_demo
        store = Store(self.db)
        seed_demo(store)
        admin = actor(store, FARAH)
        alt = register.record_alternative(
            store, admin, alternative_ref="PORTAL-9", label="Portal (fictional)",
            kind="STATUTORY_PORTAL", publisher="Board (fictional)",
            title="Page (fictional)", retrieved_at="2026-12-20",
            establishes="Filed.",
            does_not_establish="Not operative.",
            demonstration="Retrieve the instrument.")
        code, text = self.run_cli("open", "--alternative", alt["id"],
                                 "--case-ref", "RB-CASE-1", "--case-basis", "redacted")
        self.assertEqual(code, 2)
        self.assertIn("REFUSED REPLAY_NEEDS_A_DEMONSTRATION_ASKED", text)


if __name__ == "__main__":
    unittest.main()
