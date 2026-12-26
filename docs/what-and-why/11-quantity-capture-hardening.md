# ADR 11 — Quantity capture hardening: rate derivation, interval and state coherence (PR-06)

**Status:** implemented in PR-6 (audit of the PR-2 quantity slice).

## Context — system map before changes

Boundaries and flows (stocks in *italics*):

```
HTTP /v1/revisions/{id}/quantity ─▶ cases.set_quantity (boundary validation,
                                    auth/access, journal event)
                                        │
              raw text ──▶ quantities.parse_volume (pure, Decimal canonical litres)
                                        │  rate? ─▶ derive_volume_from_rate(interval)
                                        ▼
                              *batch_quantities* (one row per revision:
                               requested_raw + requested_litres + unit +
                               precision + basis + state + rate/interval/tz/source)
                                        │
        ┌───────────────┬───────────────┼────────────────┬─────────────────┐
        ▼               ▼               ▼                ▼                 ▼
 policies.        signing scope    submissions     status cap      actuals
 QUANTITY_PRESENT summary          manifest         (requested      authorised
 (zero→failed,    (raw/litres/     (quantity        litres as cap)  quantity
  missing→unknown) state)           snapshot)
```

- **Shared-parser blast radius:** `quantities.parse_volume` is the single
  parser for openings, splits, declarations, consignments/receipts and
  actuals as well as proposals. A parser change is a system-wide change;
  capture-only rules therefore belong in `cases.set_quantity`, and the
  parser itself changes only where its semantics are unambiguously wrong.
- **Feedback behaviour:** stored canonical litres flow into caps and
  balances. A wrong-but-plausible litre value (e.g. a rate-derived volume)
  is a reinforcing error — every downstream check sees consistent garbage.
  The balancing loop is capture-time structural validation: refuse to store
  a quantity whose *form* is incoherent, whatever stage later checks say.
- **SPOF:** `quantities.py`. Mitigated by keeping it pure and unit-tested
  in isolation; no DB, no I/O, deterministic Decimal arithmetic.

Audit findings against PRD §04 PR-06 / PR-35 / field contract (each probed
against the PR-2 implementation):

1. `MLD` derivation is wrong by 1000×: every rate unit was multiplied by
   1000, so `2 MLD` for a day derived 2,000 L instead of 2,000,000 L.
2. A negative `rate_value` was accepted and derived a negative measured
   volume (−120 KLD → −120,000 L stored), bypassing the parser's unsigned
   grammar via the separate-parameter path. A volume `raw` plus stray
   `rate_value` was silently ignored instead.
3. The submitted unit was discarded: `12 kL` was stored with `unit='L'`
   (the parameter default), violating "preserve original … unit". A bare
   number with an explicit unit (`raw=12, unit=kL`) stored litres=12 under
   a `KL` label.
4. State/value incoherence was stored verbatim: `state=zero` with 12,000 L,
   `state=measured` with 0 L, `state=missing` with a volume. Downstream,
   `QUANTITY_PRESENT` keys off state, so incoherent rows adjudicate wrongly.
5. Proposed intervals were only validated on the rate path: a volume with
   `end < start`, or only one bound, was stored happily (contract:
   "End must follow start"). Original interval text/offset was discarded;
   only normalised UTC survived.
6. Rate values were not retained as a normalised field (only `rate_unit`),
   and derivation never asked for the PRD-required confirmation of the
   instrument's rate definition/basis ("Treat KLD and CMD as daily
   quantities only after confirming…").
7. `precision` was free text (`banana`, `-5 L` stored) and `time_zone` was
   unvalidated (`Foo/Bar` stored).
8. Indian grouping validation let `12,00 L` through as 1200 (last group
   must be 3 digits when commas are present); derivation used float hours,
   risking binary-float drift on odd intervals.

## Considered alternatives

1. *Require positive volume at capture, including rejecting zero.*
   Rejected: PR-06 acceptance requires preserving the `zero` state
   distinctly, drafts are partial by design (§04 preamble), and proposal
   positivity is already enforced at the check stage
   (`policies.QUANTITY_PRESENT`: zero→failed, missing→unknown). Capture
   enforces *coherence* (zero⇔0 L, missing⇔no value, measured/estimated⇒
   positive); sealing enforces *positivity for a proposal*.
2. *Rate-basis as an enum (`daily_confirmed` etc.).* Rejected: the basis is
   an instrument-specific statement (meter definition, reporting basis);
   a required free-text basis recorded verbatim is attributable without
   inventing a vocabulary the PRD does not define. The pure derivation
   function stays arithmetic-only; confirmation is a capture-boundary rule.
3. *Magnitude caps on litres.* Rejected: the PRD bounds precision, not
   magnitude; Decimal is exact at any scale and an invented cap would
   refuse legitimate plant-scale values.
4. *Recreate `batch_quantities` for new columns.* Rejected: destructive and
   unnecessary — an idempotent `PRAGMA table_info` + `ALTER TABLE ADD
   COLUMN` migration in `Store.__init__` (single-sourced column list in
   `schema_pr06.py`, applied to fresh and existing databases alike) keeps
   history and is safe to re-run. Table/column identifiers are internal
   constants, never user input.
5. *Fix coherence in `parse_volume`.* Rejected: the parser is shared by
   actuals/receipts where `zero`/returned semantics differ; coherence is a
   proposal-capture rule and lives in `cases.set_quantity`.

## Decision

- `quantities.py`: per-unit daily factors (`KLD/KLPD/CMD`=1,000 L/day,
  `MLD`=1,000,000 L/day); derivation in exact Decimal seconds (no float);
  negative rate values refused in the pure function too (defence in depth);
  Indian grouping tightened (comma form ⇒ first group 1–2 digits, middle
  groups exactly 2, last group exactly 3).
- `cases.set_quantity` boundary: normalised unit retention (parsed unit
  wins; explicit unit conflict refused; bare number + explicit unit parses
  in that unit); rate/volume form conflicts and mismatched duplicate rate
  values refused; negative rate values refused; precision must parse as a
  positive volume; time zone must be an IANA name or fixed ±HH:MM offset;
  interval must have both bounds with end > start, and the original
  bound texts are retained alongside normalised UTC instants; deriving a
  volume from a rate additionally requires a recorded `rate_basis`;
  state/value coherence enforced (`missing`⇒no value, `zero`⇒0 L,
  `measured`/`estimated`⇒positive).
- Schema: `batch_quantities` gains `rate_value`, `rate_basis`,
  `proposed_interval_start_raw`, `proposed_interval_end_raw` via the
  migration helper above (also declared for fresh databases through the
  same single source).

## Consequences and second-order effects

- Existing stored rows are history and are not rewritten: a pre-PR-6
  negative derived volume, if any exists in a deployed database, remains
  visible as recorded; new writes cannot add one. (Pilot databases are
  seeded fresh; the pattern is documented for a future data audit.)
- The tightened grouping parser also governs openings, splits, transport
  and actuals quantities — all seeded/test fixtures already use canonical
  Indian grouping, and non-canonical groupings are now refused everywhere
  consistently instead of being silently renumbered at proposal capture only.
- `QUANTITY_PRESENT` outcomes are unchanged for coherent rows; incoherent
  rows that previously adjudicated on state alone can no longer be created.
- The submissions manifest and signing snapshot read explicit quantity
  fields, so new columns are additive and do not disturb sealed digests of
  previously sealed revisions.
- Failure mode shift: previously-silent misstatements (wrong unit label,
  negative measured volume, reversed window) become explicit 422s with
  machine-readable codes at capture — the balancing loop moves upstream,
  before caps, checks and balances consume the value.
