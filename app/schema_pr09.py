"""PR-09 custody columns for samples/custody_handoffs (ADR 14).

Single source for the additive columns: Store.__init__ applies them to
fresh and existing databases alike (PRAGMA table_info + ALTER TABLE ADD
COLUMN for any that are missing), so the migration is idempotent and
history-preserving — the ADR 11 pattern.  Identifiers here are internal
constants only.
"""

SAMPLE_COLUMNS = {
    "storage_ref": "TEXT NOT NULL DEFAULT ''",
}

CUSTODY_HANDOFF_COLUMNS = {
    "sender_person_id": "TEXT",
    "accepted_by_person": "TEXT",
    "received_at": "TEXT",
    "receipt_reason": "TEXT NOT NULL DEFAULT ''",
}
