"""PR-11 retained check-run inputs (ADR 16).

Single source for the additive column: Store.__init__ applies it to fresh
and existing databases alike (PRAGMA table_info + ALTER TABLE ADD COLUMN
for any that are missing), so the migration is idempotent and
history-preserving — the ADR 11 pattern.  Identifiers here are internal
constants only.
"""

CHECK_RUN_COLUMNS = {
    "input_snapshot_json": "TEXT NOT NULL DEFAULT '{}'",
}
