"""PR-71 schema: the replay, run on the same redacted case (§04).

§04's instruction is one sentence long and it is the whole section:

> Ask the incumbent team to perform the same disputed-case replay before claiming a capability gap.

PR-69 recorded the citation and the demonstration to request. This schema records the thing that
was asked for: a **replay** — one redacted case, the demonstrations that were agreed, what came
back for each, and the effort measured on both sides.

* ``replays`` — the alternative it is against, the case reference and what was redacted to produce
  it, the day it ran, and — once closed — the effort: minutes and errors for the incumbent and for
  us, the incumbent's *setup* minutes (the one-day test the plan names), and whether those numbers
  were observed by us or supplied by them. There is no column for "gap", "verdict", "score" or
  "recommendation": the disposition is derived from the rows on every read, so it cannot be
  edited into a different answer.
* ``replay_tasks`` — one row per demonstration that was **asked and agreed** (PR-69's
  ``OFFERED`` asks), created when the replay opens with no result at all. A replay cannot choose
  its own questions, and a task cannot be added after the fact; the results are
  ``REPRODUCED`` / ``NOT_REPRODUCED`` / ``NOT_ATTEMPTED``, each with the artefact that shows it
  and who saw it — ``OBSERVED`` by us, or ``SELF_REPORTED`` by the incumbent, which is not the
  same evidence and does not settle a gap.

The absences are the design: no free-text verdict, no percentage, no rank, no "they lack X".
"""
from __future__ import annotations

REPLAYS_SCHEMA = """
CREATE TABLE IF NOT EXISTS replays (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    alternative_id TEXT NOT NULL,
    -- the same disputed case, redacted: what it is, and what was taken out of it.
    case_ref TEXT NOT NULL,
    case_basis TEXT NOT NULL,
    replayed_on TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    -- measured effort, both sides.  NULL until the replay is closed.
    incumbent_minutes INTEGER,
    incumbent_errors INTEGER,
    -- the one-day test: how long the incumbent needed to *set the workflow up*, before the
    -- case was played.  §04: "If an incumbent can reproduce the core workflow and export with
    -- one day of configuration, prioritise a connector or an evidence verification service."
    incumbent_setup_minutes INTEGER,
    -- whether those three numbers were observed by us or supplied by the incumbent.  A number
    -- the incumbent reported is a claim, not a measurement.
    incumbent_source TEXT,
    our_minutes INTEGER,
    our_errors INTEGER,
    opened_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by TEXT
);
CREATE INDEX IF NOT EXISTS replays_alternative ON replays(alternative_id, created_at);

CREATE TABLE IF NOT EXISTS replay_tasks (
    id TEXT PRIMARY KEY,
    replay_id TEXT NOT NULL REFERENCES replays(id),
    -- one of §04's nine demonstrations, copied from the ask that was agreed.  The replay plays
    -- the questions that were asked of it and no others.
    task TEXT NOT NULL,
    -- NULL until the result is recorded; a closed replay has none of these NULL.
    result TEXT CHECK (result IN ('REPRODUCED','NOT_REPRODUCED','NOT_ATTEMPTED')),
    observed TEXT CHECK (observed IN ('OBSERVED','SELF_REPORTED')),
    basis_ref TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    recorded_by TEXT,
    created_at TEXT,
    UNIQUE (replay_id, task)
);
CREATE INDEX IF NOT EXISTS replay_tasks_replay ON replay_tasks(replay_id, task);
"""
