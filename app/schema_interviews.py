"""PR-65 schema: who gets the first call, and who not yet (§03).

§03 does not ask for a pipeline. It asks for **five interviews**, each with evidence that the
person has a *real purchase motive* — a cost they already pay, a budget line they control, a
proposal they asked for, or an obligation that forces the issue — and it names the people who
must be left out of the first cohort rather than counted into it: direct dischargers, unknown
or forbidden connections, workarounds that remove the discharge, and prospects who cannot
produce auditable records.

Three tables, and one of them exists only to hold a boundary:

* ``interview_registers`` — the study's purpose, its as-of date, the target number of
  interviews (five), and optionally the survey claim that prompted it. A claim can start an
  interview sequence; it cannot put a number in one.
* ``interviewees`` — one row per person: their fictional name and organisation, their role in
  *the decision* (not their job title), the date and method of the call, what was asked and
  answered, the motive and the artefact that evidences it, and — if they are excluded — one of
  the four named reasons with what it means and what would change it.
* ``closed_arrangements`` — the fallback for a connection whose two sides cannot both be
  reached: it records **which party is known and which is not**, and ``is_two_party_clearance``
  is a constant ``0`` so no reader can mistake it for both.
"""
from __future__ import annotations

INTERVIEWS_SCHEMA = """
CREATE TABLE IF NOT EXISTS interview_registers (
    id TEXT PRIMARY KEY,
    organisation_id TEXT NOT NULL,
    label TEXT NOT NULL,
    purpose TEXT NOT NULL,
    as_of TEXT NOT NULL,
    target INTEGER NOT NULL DEFAULT 5,
    claim_id TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS interview_registers_org
    ON interview_registers(organisation_id, as_of);

CREATE TABLE IF NOT EXISTS interviewees (
    id TEXT PRIMARY KEY,
    register_id TEXT NOT NULL REFERENCES interview_registers(id),
    interviewee_ref TEXT NOT NULL,
    display_name TEXT NOT NULL,
    organisation_label TEXT NOT NULL DEFAULT '',
    role_in_decision TEXT NOT NULL
        CHECK (role_in_decision IN ('BUDGET_HOLDER','TECHNICAL_SPONSOR',
                                    'OPERATIONS_OWNER','PROCUREMENT','ADVISOR','UNKNOWN')),
    interview_date TEXT NOT NULL DEFAULT '',
    interview_method TEXT NOT NULL DEFAULT ''
        CHECK (interview_method IN ('','CALL','VISIT','VIDEO','WRITTEN')),
    asked_text TEXT NOT NULL DEFAULT '',
    answer_text TEXT NOT NULL DEFAULT '',
    motive_kind TEXT NOT NULL DEFAULT ''
        CHECK (motive_kind IN ('','EXISTING_SPEND','BUDGET_LINE',
                               'REQUESTED_PROPOSAL','NAMED_OBLIGATION')),
    motive_evidence_ref TEXT NOT NULL DEFAULT '',
    motive_evidence_on TEXT NOT NULL DEFAULT '',
    motive_note TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    exclusion_reason TEXT NOT NULL DEFAULT ''
        CHECK (exclusion_reason IN ('','DIRECT_DISCHARGE',
                                    'UNKNOWN_OR_FORBIDDEN_CONNECTION',
                                    'NO_DISCHARGE_WORKAROUND',
                                    'NO_AUDITABLE_RECORDS')),
    exclusion_note TEXT NOT NULL DEFAULT '',
    exclusion_basis_ref TEXT NOT NULL DEFAULT '',
    excluded_by TEXT NOT NULL DEFAULT '',
    excluded_at TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(register_id, interviewee_ref)
);

CREATE TABLE IF NOT EXISTS closed_arrangements (
    id TEXT PRIMARY KEY,
    register_id TEXT NOT NULL REFERENCES interview_registers(id),
    interviewee_ref TEXT NOT NULL,
    arrangement_ref TEXT NOT NULL,
    known_party TEXT NOT NULL,
    unknown_party TEXT NOT NULL,
    basis_ref TEXT NOT NULL,
    -- A constant: this table exists because both sides could NOT be reached.
    is_two_party_clearance INTEGER NOT NULL DEFAULT 0
        CHECK (is_two_party_clearance = 0),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(register_id, interviewee_ref)
);
"""
