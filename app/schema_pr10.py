"""PR-10 decision-flag columns for decisions (ADR 15).

Single source for the additive columns: Store.__init__ applies them to
fresh and existing databases alike (PRAGMA table_info + ALTER TABLE ADD
COLUMN for any that are missing), so the migration is idempotent and
history-preserving — the ADR 11 pattern.  Identifiers here are internal
constants only.

flagged_for_review state machine (ADR 15): 0 = clear, 1 = flagged by a
superseding evidence import and not yet surfaced at verification,
2 = surfaced (reliance withheld) and awaiting the confirming verify.
"""

DECISION_COLUMNS = {
    "flagged_for_review": "INTEGER NOT NULL DEFAULT 0",
    "flagged_evidence_json": "TEXT NOT NULL DEFAULT '[]'",
}
