"""PR-37 schema: laboratory recognition, statutory references, deficiencies.

PRD §13 asks for applicable lab scope, dates and **recognition** verified
*independently*, and PRD §09/§13 ask the pilot to distinguish **contractual
custody** from a **statutory record** while preserving deficiencies.  Four facts
were missing from the model:

* the **laboratory** itself — a certificate's letterhead is the issuer's claim,
  so recognition (accreditation, its scope and its validity) has to be a fact the
  platform holds and can check at the date of the test;
* the **date of the test**, which is the date a scope applies to — a file's issue
  time is when the paperwork moved, not when the sample was analysed;
* the **statutory record**, which is not the same thing as a custody chain and
  must not be satisfied by one;
* the **deficiency**, which must survive the arrival of a corrected document
  rather than being overwritten by it.
"""
from __future__ import annotations

PR37_COLUMNS = {
    "evidence_files": {
        # The dates a scope applies to.  Both are distinct from `issue_time`.
        "sampled_at": "TEXT",
        "tested_at": "TEXT",
    },
    "lab_certificates": {
        "laboratory_id": "TEXT",
        "accreditation_ref": "TEXT NOT NULL DEFAULT ''",
    },
    "evidence_attestations": {
        # Who verified, and what they verified *as of* — the sampling or test
        # date when the file carries one, never an unstated "now".
        "verified_by": "TEXT NOT NULL DEFAULT ''",
        "verified_by_org": "TEXT NOT NULL DEFAULT ''",
        "as_of": "TEXT",
        "as_of_basis": "TEXT NOT NULL DEFAULT ''",
        "recognition_status": "TEXT NOT NULL DEFAULT ''",
        "reasons_json": "TEXT NOT NULL DEFAULT '[]'",
    },
}

PR37_SCHEMA = """
-- The recognition register.  A laboratory is recognised for a period and for a
-- set of matrices; both are checked at the date of the test, independently of
-- whatever the certificate says about itself.
CREATE TABLE IF NOT EXISTS laboratories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    accreditation_ref TEXT NOT NULL,
    organisation_id TEXT,
    recognised_from TEXT,
    recognised_to TEXT,
    status TEXT NOT NULL DEFAULT 'recognised'
        CHECK (status IN ('recognised','withdrawn')),
    withdraw_basis_ref TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(name, accreditation_ref)
);

CREATE TABLE IF NOT EXISTS laboratory_recognitions (
    laboratory_id TEXT NOT NULL REFERENCES laboratories(id),
    matrix TEXT NOT NULL,
    parameter TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (laboratory_id, matrix, parameter, method)
);

-- A statutory record under an Act or rule: the issuer, the provision it is
-- given under, its own reference and date, and the exceptions written on it.
-- This is deliberately not the custody chain: contractual custody records live
-- in `custody_handoffs` and can never satisfy a statutory requirement.
CREATE TABLE IF NOT EXISTS official_references (
    id TEXT PRIMARY KEY,
    requirement_kind TEXT NOT NULL
        CHECK (requirement_kind IN ('statutory','contractual')),
    statutory_basis TEXT NOT NULL DEFAULT '',
    issuer_ref TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL,
    issued_at TEXT,
    exceptions_text TEXT NOT NULL DEFAULT '',
    document_digest TEXT NOT NULL DEFAULT '',
    evidence_id TEXT,
    batch_id TEXT,
    recorded_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- A documented deficiency is preserved: it is never deleted and never silently
-- overwritten by a corrected document.  Resolving one records who closed it and
-- against what; the row stays in the history with `preserved = 1`.
CREATE TABLE IF NOT EXISTS evidence_deficiencies (
    id TEXT PRIMARY KEY,
    subject_type TEXT NOT NULL CHECK (subject_type IN ('evidence','certificate')),
    subject_id TEXT NOT NULL,
    code TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    raised_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by_reference TEXT NOT NULL DEFAULT '',
    preserved INTEGER NOT NULL DEFAULT 1
);
"""
