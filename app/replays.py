"""PR-71: the replay, run on the same redacted case (§04).

PR-69 built the register that refuses to characterise a competitor: a citation, what it does not
establish, and a demonstration to request. §04 then says what to do with the request:

> Ask the incumbent team to perform the same disputed-case replay before claiming a capability gap.

And what the answer means:

> If an incumbent can reproduce the core workflow and export with one day of configuration,
> prioritise a connector or an evidence verification service before funding a replacement platform.

So a **replay** is a record of one case played by the incumbent, and it is built so that the
answer cannot be argued into something else:

* **A replay plays the questions that were asked.** Its task rows are created, empty, from the
  register's ``OFFERED`` asks. A body that names its own tasks is refused
  ``REPLAY_TASKS_CHOSEN_BY_THE_VENDOR``; a replay with nothing asked of it is refused
  ``REPLAY_NEEDS_A_DEMONSTRATION_ASKED``; a demonstration nobody agreed to is refused
  ``REPLAY_NEEDS_AN_OFFERED_DEMONSTRATION``. Tasks cannot be added after the replay opens.
* **A replay run on a different case proves nothing about this one.** The case reference and what
  was redacted out of it are required (``REPLAY_NEEDS_THE_REDACTED_CASE``), and they are stated
  once, on the replay, so every task in it is about the same case.
* **A result carries the artefact and the observer.** Each task is ``REPRODUCED``,
  ``NOT_REPRODUCED`` or ``NOT_ATTEMPTED``, with a basis and a source: ``OBSERVED`` by us, or
  ``SELF_REPORTED`` by the incumbent. A self-reported result is not evidence
  (``SELF_REPORTED_RESULT_CANNOT_SETTLE_A_GAP``), and a closed replay cannot be edited
  (``REPLAY_ALREADY_CLOSED``).
* **Closing needs the whole replay.** Every task answered
  (``REPLAY_NEEDS_EVERY_TASK_RECORDED``) and effort measured on both sides
  (``REPLAY_WITHOUT_MEASURED_EFFORT``): minutes and errors for the incumbent, minutes and errors
  for us, and the incumbent's **setup** minutes — the one-day test — plus whether those three
  numbers were observed or supplied by them.
* **The disposition is derived, never stored.** ``NOT_RUN``, ``GAP_UNPROVEN``,
  ``GAP_SUPPORTS_THE_PLATFORM`` or ``CONNECTOR_OR_VERIFIER_FIRST``, computed from the rows on
  every read, with the reasons that produced it. Nothing in the schema can be edited into a
  different verdict.

What a replay still does not establish is printed beside the verdict: feature absence beyond these
tasks, category uniqueness, exclusive datasets and willingness to pay all stay ``UNRESOLVED``, and
so does anything about a buyer's budget. A replay shows what one team did with one case on one day.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import auth
from .auth import Actor
from .db import Store
from .errors import ApiError, concealed_not_found, missing_basis, validation
from .util import new_id, now_iso, parse_date

#: What a task can have come back as.  There is no "PARTIAL": a partial is a ``NOT_REPRODUCED``
#: with the part that was missing named in its note and its basis.
RESULTS = ("REPRODUCED", "NOT_REPRODUCED", "NOT_ATTEMPTED")

#: Who saw it.  ``SELF_REPORTED`` is what the incumbent says; it is kept, and it cannot settle
#: a gap because it is a statement rather than an observation.
SOURCES = ("OBSERVED", "SELF_REPORTED")

#: Derived, never stored.  ``NOT_RUN`` until the replay is closed.
DISPOSITIONS = ("NOT_RUN", "GAP_UNPROVEN", "GAP_SUPPORTS_THE_PLATFORM",
                "CONNECTOR_OR_VERIFIER_FIRST")

#: §04's one day of configuration, in minutes.
ONE_DAY_MINUTES = 480

#: The four things §04 leaves unresolved no matter what a replay shows.
UNRESOLVED_ITEMS = ("feature_absence", "category_uniqueness", "exclusive_dataset",
                    "willingness_to_pay")

RULE = ("A workflow gap remains unproven until the same redacted case has been replayed. A replay "
        "shows what one team did with one case on one day — not a category, not a market, and "
        "not what a buyer will pay.")

#: Bodies that would let a caller write the verdict instead of measuring it.
VERDICT_KEYS = ("gap", "gap_established", "verdict", "score", "ranking", "better_than",
                "worse_than", "recommendation", "feature_absence", "category_unique",
                "exclusive_dataset", "willingness_to_pay")

def _task_means() -> dict:
    """PR-69's task sentences, imported lazily to keep the modules independent at import time."""
    from .alternatives import TASK_MEANS as means
    return means


# ------------------------------------------------------------------ helpers --
def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def _org(store: Store, actor: Actor) -> str:
    return actor.acting_org_id


def _refuse_verdict(body: dict) -> None:
    present = sorted(key for key in VERDICT_KEYS if key in (body or {}))
    if present:
        raise ApiError(
            422, "REPLAY_CANNOT_CARRY_A_VERDICT",
            "A replay records what happened and what it cost. It does not carry a verdict, a "
            "score or a claim about a category: the disposition is derived from the rows on "
            "every read, and the four things §04 leaves unresolved are not fields.",
            next_actions=["RECORD_THE_TASKS_AND_THE_EFFORT"], fields=present)


def _replay_or_404(store: Store, actor: Actor, replay_id) -> dict:
    row = store.q1("SELECT * FROM replays WHERE id=?", (_text(replay_id),))
    if not row or row["organisation_id"] != _org(store, actor):
        raise concealed_not_found()
    return dict(row)


def _tasks(store: Store, replay_id) -> list:
    return [dict(row) for row in store.q(
        "SELECT * FROM replay_tasks WHERE replay_id=? ORDER BY rowid", (replay_id,))]


def _alternative(store: Store, actor: Actor, alternative_id) -> dict:
    from .alternatives import _alternative_or_404
    return _alternative_or_404(store, actor, alternative_id)


def _minutes(value, field) -> int:
    if isinstance(value, bool) or value is None:
        raise ApiError(422, "REPLAY_WITHOUT_MEASURED_EFFORT",
                       "Effort is measured in whole minutes on both sides. A replay without "
                       "the measurement cannot be compared with anything.",
                       next_actions=["MEASURE_THE_EFFORT"], missing_field=field)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ApiError(422, "EFFORT_NOT_A_MEASUREMENT",
                       "Effort is a whole number of minutes.",
                       next_actions=["MEASURE_THE_EFFORT"], field=field, given=str(value))
    if number < 0:
        raise validation("Effort cannot be negative.", field=field)
    return number


# --------------------------------------------------------------------- open --
def open_replay(store: Store, actor: Actor, alternative_id, *, case_ref, case_basis,
                replayed_on=None, note="", extra=None) -> dict:
    """Open a replay on one redacted case, playing the demonstrations that were agreed."""
    alternative = _alternative(store, actor, alternative_id)
    auth.check_action(store, actor, "gap_replay")
    _refuse_verdict(extra or {})
    if (extra or {}).get("tasks") is not None:
        raise ApiError(
            422, "REPLAY_TASKS_CHOSEN_BY_THE_VENDOR",
            "A replay plays the demonstrations that were asked of this alternative and agreed "
            "in the register — not a list chosen at the replay. Ask for the demonstration "
            "first, and let the incumbent agree or refuse it on the record.",
            next_actions=["ASK_FOR_THE_DEMONSTRATION"],
            offered=[ask["task"] for ask in _offered(store, alternative["id"])])
    for field, value, hint in (
            ("case_ref", case_ref, "the same disputed case, by reference"),
            ("case_basis", case_basis, "what was redacted out of the case to produce the copy")):
        if not _text(value):
            raise missing_basis(f"{field} ({hint})")
    offered = _offered(store, alternative["id"])
    if not offered:
        asked = store.q("SELECT id FROM alternative_asks WHERE alternative_id=?",
                        (alternative["id"],))
        if not asked:
            raise ApiError(
                409, "REPLAY_NEEDS_A_DEMONSTRATION_ASKED",
                "Nothing has been asked of this alternative yet, so there is nothing to replay. "
                "Record the demonstration to request first, and let the incumbent answer it.",
                next_actions=["ASK_FOR_THE_DEMONSTRATION"])
        raise ApiError(
            409, "REPLAY_NEEDS_AN_OFFERED_DEMONSTRATION",
            "The demonstrations asked of this alternative were refused. A refusal is the "
            "answer; a replay of a demonstration nobody agreed to would be a demonstration of "
            "our own workflow.",
            next_actions=["ASK_FOR_ANOTHER_DEMONSTRATION"])
    played = parse_date(_text(replayed_on) if replayed_on else now_iso()[:10], "replayed_on")
    replay_id = new_id("RPL")
    with store.tx() as conn:
        conn.execute(
            "INSERT INTO replays(id,organisation_id,alternative_id,case_ref,case_basis,"
            "replayed_on,note,opened_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (replay_id, alternative["organisation_id"], alternative["id"],
             _text(case_ref), _text(case_basis), str(played), _text(note),
             actor.person_id, now_iso()))
        for ask in offered:
            conn.execute(
                "INSERT INTO replay_tasks(id,replay_id,task) VALUES(?,?,?)",
                (new_id("RPT"), replay_id, ask["task"]))
        store.append_event(conn, organisation_id=alternative["organisation_id"],
                           project_id=None, actor_person_id=actor.person_id,
                           action="REPLAY_OPENED", entity_type="replay",
                           entity_id=replay_id,
                           payload={"alternative_id": alternative["id"],
                                    "case_ref": _text(case_ref),
                                    "tasks": [ask["task"] for ask in offered]})
    return get_replay(store, actor, replay_id)


def _offered(store: Store, alternative_id) -> list:
    return [dict(row) for row in store.q(
        "SELECT * FROM alternative_asks WHERE alternative_id=? AND response='OFFERED' "
        "ORDER BY rowid", (alternative_id,))]


def get_replay(store: Store, actor: Actor, replay_id) -> dict:
    row = _replay_or_404(store, actor, replay_id)
    return _public(store, actor, row)


def list_replays(store: Store, actor: Actor, alternative_id=None) -> dict:
    params, where = [_org(store, actor)], "organisation_id=?"
    if alternative_id:
        where += " AND alternative_id=?"
        params.append(_alternative(store, actor, alternative_id)["id"])
    rows = [dict(row) for row in store.q(
        f"SELECT * FROM replays WHERE {where} ORDER BY created_at, rowid", tuple(params))]
    items = [_public(store, actor, row) for row in rows]
    return {"replays": items, "count": len(items),
            "by_disposition": {name: sum(1 for i in items if i["disposition"] == name)
                               for name in DISPOSITIONS},
            "rule": RULE}


# ------------------------------------------------------------------- record --
def record_task_result(store: Store, actor: Actor, replay_id, *, task, result, observed,
                       basis_ref, note="", extra=None) -> dict:
    """Record one demonstration's result, the artefact behind it and who saw it."""
    replay = _replay_or_404(store, actor, replay_id)
    auth.check_action(store, actor, "gap_replay")
    _refuse_verdict(extra or {})
    if replay["closed_at"]:
        raise ApiError(409, "REPLAY_ALREADY_CLOSED",
                       "This replay is closed. Corrections are a new replay of the same case, "
                       "never an edit to what was observed.",
                       next_actions=["OPEN_A_FOLLOW_UP_REPLAY"])
    tasks = {row["task"]: row for row in _tasks(store, replay["id"])}
    task_code = _text(task).upper()
    if task_code not in tasks:
        raise ApiError(404, "TASK_NOT_ON_THIS_REPLAY",
                       "This replay plays the demonstrations that were asked of the alternative "
                       "and agreed. That demonstration is not one of them.",
                       next_actions=["READ_THE_REPLAY"],
                       tasks_on_this_replay=sorted(tasks))
    row = tasks[task_code]
    if row["result"]:
        raise ApiError(409, "REPLAY_TASK_ALREADY_RECORDED",
                       "This demonstration already has its result. A second reading is a new "
                       "replay, not an edit.",
                       next_actions=["OPEN_A_FOLLOW_UP_REPLAY"], recorded=row["result"])
    result_code = _text(result).upper()
    if result_code not in RESULTS:
        raise validation("result must be REPRODUCED, NOT_REPRODUCED or NOT_ATTEMPTED.",
                         code="RESULT_NOT_RECOGNISED", allowed=list(RESULTS))
    source = _text(observed).upper()
    if source not in SOURCES:
        raise validation("observed must be OBSERVED or SELF_REPORTED.",
                         code="OBSERVER_NOT_RECOGNISED", allowed=list(SOURCES))
    if not _text(basis_ref):
        raise missing_basis("basis_ref (the artefact that shows what happened)")
    with store.tx() as conn:
        conn.execute(
            "UPDATE replay_tasks SET result=?, observed=?, basis_ref=?, note=?, recorded_by=?, "
            "created_at=? WHERE id=?",
            (result_code, source, _text(basis_ref), _text(note), actor.person_id,
             now_iso(), row["id"]))
        store.append_event(conn, organisation_id=replay["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="REPLAY_TASK_RECORDED", entity_type="replay_task",
                           entity_id=row["id"],
                           payload={"replay_id": replay["id"], "task": task_code,
                                    "result": result_code, "observed": source})
    return get_replay(store, actor, replay["id"])


def record_effort(store: Store, actor: Actor, replay_id, *, incumbent_minutes,
                  our_minutes, incumbent_setup_minutes, incumbent_source,
                  incumbent_errors=0, our_errors=0, extra=None) -> dict:
    """Measure the replay on both sides — including the one-day setup test."""
    replay = _replay_or_404(store, actor, replay_id)
    auth.check_action(store, actor, "gap_replay")
    _refuse_verdict(extra or {})
    if replay["closed_at"]:
        raise ApiError(409, "REPLAY_ALREADY_CLOSED",
                       "This replay is closed; its effort is what was measured on the day.",
                       next_actions=["OPEN_A_FOLLOW_UP_REPLAY"])
    source = _text(incumbent_source).upper()
    if source not in SOURCES:
        raise validation("incumbent_source must be OBSERVED or SELF_REPORTED.",
                         code="OBSERVER_NOT_RECOGNISED", allowed=list(SOURCES))
    numbers = {
        "incumbent_minutes": _minutes(incumbent_minutes, "incumbent_minutes"),
        "our_minutes": _minutes(our_minutes, "our_minutes"),
        "incumbent_setup_minutes": _minutes(incumbent_setup_minutes,
                                           "incumbent_setup_minutes"),
        "incumbent_errors": _minutes(incumbent_errors or 0, "incumbent_errors"),
        "our_errors": _minutes(our_errors or 0, "our_errors"),
    }
    with store.tx() as conn:
        conn.execute(
            "UPDATE replays SET incumbent_minutes=?, incumbent_errors=?, "
            "incumbent_setup_minutes=?, incumbent_source=?, our_minutes=?, our_errors=? "
            "WHERE id=?",
            (numbers["incumbent_minutes"], numbers["incumbent_errors"],
             numbers["incumbent_setup_minutes"], source, numbers["our_minutes"],
             numbers["our_errors"], replay["id"]))
        store.append_event(conn, organisation_id=replay["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="REPLAY_EFFORT_RECORDED", entity_type="replay",
                           entity_id=replay["id"], payload=dict(numbers, source=source))
    return get_replay(store, actor, replay["id"])


def close_replay(store: Store, actor: Actor, replay_id) -> dict:
    """Close the replay: every demonstration answered, effort measured."""
    replay = _replay_or_404(store, actor, replay_id)
    auth.check_action(store, actor, "gap_replay")
    if replay["closed_at"]:
        raise ApiError(409, "REPLAY_ALREADY_CLOSED",
                       "This replay is already closed.",
                       next_actions=["READ_THE_REPLAY"],
                       closed_at=replay["closed_at"])
    tasks = _tasks(store, replay["id"])
    missing = [row["task"] for row in tasks if not row["result"]]
    if missing:
        raise ApiError(422, "REPLAY_NEEDS_EVERY_TASK_RECORDED",
                       "Every demonstration in this replay needs its result before the replay "
                       "can say anything — including the ones that were not attempted.",
                       next_actions=["RECORD_THE_REMAINING_TASKS"], tasks=missing)
    if replay["incumbent_minutes"] is None or replay["our_minutes"] is None \
            or replay["incumbent_setup_minutes"] is None:
        raise ApiError(422, "REPLAY_WITHOUT_MEASURED_EFFORT",
                       "The effort has not been measured on both sides. A replay without it "
                       "cannot be compared with anything, and §04's one-day test cannot be run.",
                       next_actions=["MEASURE_THE_EFFORT"])
    with store.tx() as conn:
        conn.execute("UPDATE replays SET closed_at=?, closed_by=? WHERE id=?",
                     (now_iso(), actor.person_id, replay["id"]))
        store.append_event(conn, organisation_id=replay["organisation_id"], project_id=None,
                           actor_person_id=actor.person_id,
                           action="REPLAY_CLOSED", entity_type="replay",
                           entity_id=replay["id"],
                           payload={"disposition": disposition_of(
                               dict(replay, closed_at=now_iso()), tasks)[0]})
    return get_replay(store, actor, replay["id"])


# ------------------------------------------------------------------ reading --
def disposition_of(replay: dict, tasks) -> tuple:
    """`(disposition, reasons)` — computed from the rows; never stored, never editable."""
    if not replay.get("closed_at"):
        return "NOT_RUN", [{"code": "REPLAY_NOT_CLOSED",
                            "detail": "The replay is still open; nothing is known yet."}]
    unattempted = [row["task"] for row in tasks if row["result"] == "NOT_ATTEMPTED"]
    failed = [row["task"] for row in tasks if row["result"] == "NOT_REPRODUCED"]
    self_reported = [row["task"] for row in tasks if row["observed"] == "SELF_REPORTED"]
    if unattempted:
        return "GAP_UNPROVEN", [{
            "code": "TASKS_NOT_ATTEMPTED",
            "detail": ("Not every demonstration was attempted, so the replay is a partial "
                       "reading of the workflow."),
            "tasks": unattempted}]
    if self_reported:
        return "GAP_UNPROVEN", [{
            "code": "SELF_REPORTED_RESULT_CANNOT_SETTLE_A_GAP",
            "detail": ("Some results were reported by the incumbent rather than observed. A "
                       "statement is not a demonstration."),
            "tasks": self_reported}]
    setup = replay.get("incumbent_setup_minutes")
    if failed:
        return "GAP_SUPPORTS_THE_PLATFORM", [{
            "code": "NOT_REPRODUCED",
            "detail": ("These demonstrations were observed and were not reproduced by the "
                       "incumbent on the same redacted case."),
            "tasks": failed}]
    if setup is not None and setup <= ONE_DAY_MINUTES:
        return "CONNECTOR_OR_VERIFIER_FIRST", [{
            "code": "INCUMBENT_REPRODUCED_WITHIN_ONE_DAY",
            "detail": ("The incumbent reproduced the workflow and the export with "
                       f"{setup} minutes of configuration — within §04's one day. The plan says "
                       "to prioritise a connector or an evidence verification service before "
                       "funding a replacement platform."),
            "setup_minutes": setup, "one_day_minutes": ONE_DAY_MINUTES}]
    return "GAP_UNPROVEN", [{
        "code": "INCUMBENT_REPRODUCED_AFTER_MORE_THAN_ONE_DAY",
        "detail": ("The incumbent reproduced the workflow, but not within one day of "
                   "configuration. That is a slower incumbent, not a gap."),
        "setup_minutes": setup, "one_day_minutes": ONE_DAY_MINUTES}]


def _public(store: Store, actor: Actor, row: dict) -> dict:
    tasks = _tasks(store, row["id"])
    means = _task_means()
    disposition, reasons = disposition_of(row, tasks)
    alternative = store.q1("SELECT * FROM alternatives WHERE id=?", (row["alternative_id"],))
    effort = None
    if row["incumbent_minutes"] is not None:
        effort = {
            "incumbent_minutes": row["incumbent_minutes"],
            "incumbent_errors": row["incumbent_errors"],
            "incumbent_setup_minutes": row["incumbent_setup_minutes"],
            "incumbent_source": row["incumbent_source"],
            "our_minutes": row["our_minutes"],
            "our_errors": row["our_errors"],
            "self_reported": row["incumbent_source"] == "SELF_REPORTED",
        }
    return {
        "id": row["id"],
        "organisation_id": row["organisation_id"],
        "alternative": {"id": row["alternative_id"],
                        "alternative_ref": alternative["alternative_ref"] if alternative else "",
                        "label": alternative["label"] if alternative else "",
                        "kind": alternative["kind"] if alternative else ""},
        "case": {"case_ref": row["case_ref"], "case_basis": row["case_basis"],
                 "replayed_on": row["replayed_on"]},
        "state": "CLOSED" if row["closed_at"] else "OPEN",
        "closed_at": row["closed_at"],
        "tasks": [{**{key: task[key] for key in ("task", "result", "observed", "basis_ref",
                                                 "note", "recorded_by")},
                   "task_means": means.get(task["task"], "")} for task in tasks],
        "counts": {
            "total": len(tasks),
            "recorded": sum(1 for task in tasks if task["result"]),
            "reproduced": sum(1 for task in tasks if task["result"] == "REPRODUCED"),
            "not_reproduced": sum(1 for task in tasks if task["result"] == "NOT_REPRODUCED"),
            "not_attempted": sum(1 for task in tasks if task["result"] == "NOT_ATTEMPTED"),
            "self_reported": sum(1 for task in tasks
                                 if task["observed"] == "SELF_REPORTED"),
        },
        "effort": effort,
        "disposition": disposition,
        "reasons": reasons,
        "workflow_gap": ("SUPPORTED_BY_THIS_REPLAY"
                         if disposition == "GAP_SUPPORTS_THE_PLATFORM" else "UNPROVEN"),
        "gap_established": disposition == "GAP_SUPPORTS_THE_PLATFORM",
        "one_day_test": {
            "setup_minutes": row["incumbent_setup_minutes"],
            "one_day_minutes": ONE_DAY_MINUTES,
            "within_one_day": (None if row["incumbent_setup_minutes"] is None
                               else row["incumbent_setup_minutes"] <= ONE_DAY_MINUTES),
            "basis": ("§04: if an incumbent can reproduce the core workflow and export with one "
                      "day of configuration, prioritise a connector or evidence verification "
                      "service before funding a replacement platform."),
        },
        "unresolved": {item: "UNRESOLVED" for item in UNRESOLVED_ITEMS},
        "shows": ("What one team did with this redacted case, on the day it was replayed, and "
                  "what it cost them."),
        "does_not_show": [
            "feature absence beyond the demonstrations in this replay",
            "that no other tool or team could do this",
            "category uniqueness: that this combination of work is not offered elsewhere",
            "exclusive datasets, or anything about a buyer's budget or willingness to pay",
        ],
        "rule": RULE,
        "next_action": {
            "NOT_RUN": "FINISH_THE_REPLAY",
            "GAP_UNPROVEN": "RECORD_AN_OBSERVED_REPLAY",
            "GAP_SUPPORTS_THE_PLATFORM": "CONTINUE_THE_PILOT",
            "CONNECTOR_OR_VERIFIER_FIRST": "LICENCE_A_CONNECTOR_OR_VERIFICATION_SERVICE",
        }[disposition],
        "decides": False,
        "not_a_purchase_recommendation": True,
        "opened_by": row["opened_by"],
        "created_at": row["created_at"],
    }


def report(store: Store, actor: Actor, replay_id) -> dict:
    """The replay as a reader gets it: the rows, the effort, the disposition, and the limits."""
    return get_replay(store, actor, replay_id)


def for_alternative(store: Store, alternative_id) -> list:
    """Replay summaries for a register row — used by `alternatives` without an actor."""
    rows = store.q("SELECT * FROM replays WHERE alternative_id=? ORDER BY created_at, rowid",
                   (alternative_id,))
    out = []
    for row in rows:
        tasks = _tasks(store, row["id"])
        disposition, _ = disposition_of(dict(row), tasks)
        out.append({"id": row["id"], "case_ref": row["case_ref"],
                    "replayed_on": row["replayed_on"],
                    "state": "CLOSED" if row["closed_at"] else "OPEN",
                    "disposition": disposition, "closed_at": row["closed_at"]})
    return out


def summary_for_org(store: Store, organisation_id) -> dict:
    rows = [dict(row) for row in store.q(
        "SELECT * FROM replays WHERE organisation_id=? ORDER BY created_at, rowid",
        (organisation_id,))]
    counts = {name: 0 for name in DISPOSITIONS}
    for row in rows:
        disposition, _ = disposition_of(row, _tasks(store, row["id"]))
        counts[disposition] += 1
    return {"replays_recorded": len(rows),
            "by_disposition": counts,
            "closed": sum(1 for row in rows if row["closed_at"]),
            "open": sum(1 for row in rows if not row["closed_at"])}


# --------------------------------------------------------------------- CLI --
def _cli(argv=None) -> int:  # pragma: no cover - exercised through the command line
    parser = argparse.ArgumentParser(
        prog="python3 -m app.replays",
        description="PR-71: the replay on the same redacted case (Delivery Plan §04).")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None)
    common.add_argument("--json", action="store_true")
    common.add_argument("--person", default="PER-FARAH-DEMO")
    sub = parser.add_subparsers(dest="command")

    opening = sub.add_parser("open", parents=[common])
    opening.add_argument("--alternative", required=True)
    opening.add_argument("--case-ref", required=True)
    opening.add_argument("--case-basis", required=True)
    opening.add_argument("--replayed-on", default=None)

    recording = sub.add_parser("task", parents=[common])
    recording.add_argument("--replay", required=True)
    recording.add_argument("--task", required=True)
    recording.add_argument("--result", required=True)
    recording.add_argument("--observed", required=True)
    recording.add_argument("--basis-ref", required=True)
    recording.add_argument("--note", default="")

    effort = sub.add_parser("effort", parents=[common])
    effort.add_argument("--replay", required=True)
    effort.add_argument("--incumbent-minutes", type=int, required=True)
    effort.add_argument("--incumbent-setup-minutes", type=int, required=True)
    effort.add_argument("--incumbent-source", required=True)
    effort.add_argument("--our-minutes", type=int, required=True)
    effort.add_argument("--incumbent-errors", type=int, default=0)
    effort.add_argument("--our-errors", type=int, default=0)

    closing = sub.add_parser("close", parents=[common])
    closing.add_argument("--replay", required=True)

    showing = sub.add_parser("show", parents=[common])
    showing.add_argument("--replay", required=True)

    listing = sub.add_parser("list", parents=[common])
    listing.add_argument("--alternative", default=None)

    args = parser.parse_args(argv)
    from . import auth as authsvc
    from .seed import seed_demo
    store = Store(args.db or ":memory:")
    seed_demo(store)
    membership = store.q1(
        "SELECT organisation_id FROM memberships WHERE person_id=? AND "
        "status='active' ORDER BY role LIMIT 1", (args.person,))
    if not membership:
        print(f"REFUSED PERSON_UNRESOLVED: {args.person} holds no active membership.")
        return 2
    session = authsvc.create_session(store, person_id=args.person,
                                     acting_org_id=membership["organisation_id"],
                                     mfa_verified=True)
    actor = authsvc.actor_from_token(store, session["token"])
    try:
        if args.command == "open":
            out = open_replay(store, actor, args.alternative, case_ref=args.case_ref,
                              case_basis=args.case_basis, replayed_on=args.replayed_on)
        elif args.command == "task":
            out = record_task_result(store, actor, args.replay, task=args.task,
                                     result=args.result, observed=args.observed,
                                     basis_ref=args.basis_ref, note=args.note)
        elif args.command == "effort":
            out = record_effort(store, actor, args.replay,
                                incumbent_minutes=args.incumbent_minutes,
                                our_minutes=args.our_minutes,
                                incumbent_setup_minutes=args.incumbent_setup_minutes,
                                incumbent_source=args.incumbent_source,
                                incumbent_errors=args.incumbent_errors,
                                our_errors=args.our_errors)
        elif args.command == "close":
            out = close_replay(store, actor, args.replay)
        elif args.command == "show":
            out = get_replay(store, actor, args.replay)
        else:
            out = list_replays(store, actor, args.alternative)
    except ApiError as error:
        print(json.dumps(error.body("cli"), indent=2, sort_keys=True)
              if args.json else f"REFUSED {error.code}: {error.message}")
        return 2
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
        return 0
    if args.command == "list":
        for item in out["replays"]:
            print(f"{item['id']:<20} {item['state']:<7} {item['disposition']:<28} "
                  f"{item['case']['case_ref']}")
        return 0
    print(f"{out['id']}  {out['state']}  {out['disposition']}")
    print(f"  case: {out['case']['case_ref']} — {out['case']['case_basis']}")
    for task in out["tasks"]:
        print(f"  {task['task']:<38} {str(task['result'] or '-'):<15} {task['observed'] or ''}")
    for reason in out["reasons"]:
        print(f"  {reason['code']}: {reason['detail']}")
    print(f"  gap established: {out['gap_established']}   next: {out['next_action']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli())
