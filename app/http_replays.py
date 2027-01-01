"""PR-71 HTTP surface: the replay on the same redacted case (§04).

A replay is the §04 study carried out: the demonstrations that were agreed in the register, played
against one redacted case, with the effort measured on both sides. Opening, recording and closing
are the owning organisation's own act (``gap_replay``), the same class as the register itself.

Every route can only *lower* what the record claims. There is no endpoint that writes a verdict, a
score, a percentage or a claim about a category: the disposition is derived on every read from the
task rows and the measured effort, and the four things §04 leaves unresolved are printed as
unresolved on every response.

Routes:

* ``POST /v1/alternatives/{alternative_id}/replays`` — open a replay on one redacted case: the
  task rows come from the register's agreed demonstrations, never from the request body.
* ``GET  /v1/alternatives/{alternative_id}/replays`` — the replays against one alternative.
* ``GET  /v1/replays/{replay_id}`` — one replay: tasks, effort, disposition, reasons, limits.
* ``GET  /v1/replays/{replay_id}/report`` — the same, named for what a reader is asking for.
* ``POST /v1/replays/{replay_id}/tasks`` — record a demonstration's result, its artefact and who
  saw it (``OBSERVED`` or ``SELF_REPORTED``).
* ``POST /v1/replays/{replay_id}/effort`` — measure both sides, including the one-day setup test.
* ``POST /v1/replays/{replay_id}/close`` — close it: every task answered, effort measured.
"""
from __future__ import annotations

from . import replays
from .auth import Actor
from .db import Store


class ReplayHandlers:
    def __init__(self, store: Store):
        self.store = store

    def open_replay(self, actor: Actor, params, query, body):
        return 201, replays.open_replay(
            self.store, actor, params["alternative_id"],
            case_ref=body.get("case_ref"), case_basis=body.get("case_basis"),
            replayed_on=body.get("replayed_on"), note=body.get("note") or "",
            extra=body)

    def list_replays(self, actor: Actor, params, query, body):
        return 200, replays.list_replays(self.store, actor, params["alternative_id"])

    def get_replay(self, actor: Actor, params, query, body):
        return 200, replays.get_replay(self.store, actor, params["replay_id"])

    def replay_report(self, actor: Actor, params, query, body):
        return 200, replays.report(self.store, actor, params["replay_id"])

    def record_replay_task(self, actor: Actor, params, query, body):
        return 201, replays.record_task_result(
            self.store, actor, params["replay_id"],
            task=body.get("task"), result=body.get("result"),
            observed=body.get("observed") or body.get("observed_by"),
            basis_ref=body.get("basis_ref"), note=body.get("note") or "",
            extra=body)

    def record_replay_effort(self, actor: Actor, params, query, body):
        return 200, replays.record_effort(
            self.store, actor, params["replay_id"],
            incumbent_minutes=body.get("incumbent_minutes"),
            our_minutes=body.get("our_minutes"),
            incumbent_setup_minutes=body.get("incumbent_setup_minutes"),
            incumbent_source=body.get("incumbent_source"),
            incumbent_errors=body.get("incumbent_errors") or 0,
            our_errors=body.get("our_errors") or 0,
            extra=body)

    def close_replay(self, actor: Actor, params, query, body):
        return 200, replays.close_replay(self.store, actor, params["replay_id"])
