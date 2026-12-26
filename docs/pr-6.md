# PR 6 — Quantity capture audit (PR-06)

**Requirement IDs:** PR-06 (with PR-35 unit/time rules) · **Acceptance:**
PRD §04 PR-06 row ("round-trip 12 kL and 12,000 L; preserve missing, zero,
estimated and measured states; reject an unqualified comparison to a daily
rate"), §04 field contract (`proposal.amount`, `proposal.window`), §04
Indian-quantities rules, A16 · **Delivery-plan iteration:** §12 Iteration 4
("case identity") — audit pass over the quantity slice first delivered in
PR 2 ·
**Planning:** [`docs/what-and-why/01-quantities.md`](what-and-why/01-quantities.md)
(as amended), [`11-quantity-capture-hardening.md`](what-and-why/11-quantity-capture-hardening.md)

> Scope guard: PR-06 was nominally implemented in PR 2
> (`app/quantities.py` + `cases.set_quantity`). This iteration audits that
> slice against the PRD wording and hardens the capture boundary. Transport,
> actuals and closeout keep consuming the same canonical litres unchanged;
> no new signing/policy behaviour is added.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/quantities.py` (extended) | Per-unit daily-rate factors (`MLD` ≠ `KLD`); exact Decimal-seconds derivation (no float hours); negative-rate refusal in the pure function; canonical Indian grouping enforced (last group exactly 3 digits) |
| `app/cases.py` (extended) | Capture-boundary coherence in `set_quantity`: submitted-unit retention and conflict refusal, bare-number + explicit unit, rate/volume form conflicts, negative rate refusal, precision and time-zone validation, complete ordered proposed window with original bound texts retained, recorded `rate_basis` required to derive from a rate, state/value coherence |
| `app/schema_pr06.py` + `app/db.py` | `rate_value`, `rate_basis`, `proposed_interval_start_raw`, `proposed_interval_end_raw` columns added idempotently to fresh and existing databases (`PRAGMA table_info` + `ALTER TABLE ADD COLUMN`) |
| `app/http_api.py` | Quantity handler passes `unit`/`rate_basis` through honestly (no forced `L` default); `/health` release → `pr-6` |
| `tests/test_pr06_quantity.py`, `tests/test_http_pr6.py` | 19 new tests (161 total); two legacy rate-derivation tests updated to supply the now-required rate basis |

### Defects found by the audit (each covered by a failing-first test)

1. **`MLD` derivation wrong by 1000×.** Every rate unit used the KLD factor:
   `2 MLD` for a day derived 2,000 L instead of 2,000,000 L (probe-verified).
2. **Negative rates stored as negative measured volumes.** `rate_value=-120`
   bypassed the parser's unsigned grammar and derived −120,000 L. A volume
   `raw` plus a stray `rate_value` was silently ignored.
3. **Submitted unit discarded.** `12 kL` was stored as `unit='L'`; a bare
   number with `unit='kL'` stored 12 litres under a `KL` label.
4. **Incoherent state/value pairs stored** (`zero` with 12,000 L,
   `measured` with 0 L, `missing` with a volume) — downstream checks key
   off state, so these adjudicated wrongly.
5. **Window validated only on the rate path.** End-before-start and
   single-bound windows were stored for volumes; original bound text/offset
   was discarded (contract: "End must follow start. Keep original input,
   offset and approved source").
6. **Rate value not retained; no basis confirmation.** Only `rate_unit`
   was stored, and derivation never asked for the PRD-required confirmation
   of the instrument's rate definition/basis.
7. **`precision` and `time_zone` were free text** (`banana`, `Foo/Bar`
   stored). Precision must now parse as a positive volume; the zone must be
   an IANA name or fixed ±HH:MM offset.
8. **Non-canonical Indian grouping accepted** (`12,00 L` → 1200) and
   float-hour derivation drift risk on odd intervals.

### Behaviour highlights

- **Round-trip and retention:** `12 kL` ⇄ `12,000 L` ⇄ `12 m³` all
  normalise to `12000` canonical litres, with `requested_raw`, the submitted
  `unit`, precision, basis, state, interval (normalised **and** original),
  time zone and measurement source all retained on the row.
- **States preserved coherently:** `missing` (no value), `zero` (0 L),
  `estimated`, `measured` (positive) — incoherent pairs are refused at
  capture with `INCONSISTENT_QUANTITY_STATE`. Proposal positivity stays a
  check-stage rule (`QUANTITY_PRESENT`: zero→failed, missing→unknown), so
  draft partiality is preserved.
- **Rates:** a rate is never a volume. Derivation requires a complete
  ordered interval **and** a recorded `rate_basis`; factors are exact
  (`KLD/KLPD/CMD` = 1,000 L/day, `MLD` = 1,000,000 L/day) and arithmetic is
  Decimal-seconds exact (90 KLD × 61 min = 3,812.5 L). `rate_value` is now
  a retained normalised column.
- **Parser blast radius contained:** grouping tightening and the MLD factor
  live in the shared pure parser (all fixtures already use canonical forms);
  capture-only rules live in `cases.set_quantity`, so actuals/receipts
  semantics are unchanged. Mass (`kg`) remains refused as a volume unit
  everywhere — weighbridge evidence never silently becomes litres.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| Round-trip 12 kL / 12,000 L; raw+normalised retained | `quantities.parse_volume`, `cases.set_quantity` | `test_quantities.TestVolumeNormalisation`, `TestCaptureRetention` |
| Missing/zero/estimated/measured preserved | state coherence in `set_quantity` | `TestStateCoherence`, legacy `TestQuantityCapture` |
| Reject unqualified daily-rate comparison | interval + `rate_basis` gate | `TestWindowAndRateCapture`, HTTP gate test |
| Correct rate factors incl. MLD (PR-35/A16 family) | `RATE_LITRES_PER_DAY`, Decimal derivation | `TestPureRateDerivation` |
| Window contract (bounds, order, originals) | interval validation + `*_raw` columns | `test_window_requires_both_bounds_in_order_and_keeps_originals` |
| Indian grouping canonical or refused | `validate_indian_grouping` | `TestIndianGroupingStrictness` |
| Precision / time-zone capture | boundary validators | `test_precision_and_timezone_validated` |

Run the suite (161 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py    # syntax gate (no linter is vendored)
```

Release marker: `/health` → `pr-6`.

## Known limitations of this slice (honest list)

- **Pre-existing stored rows are not rewritten.** A database created before
  PR-6 keeps any historical incoherent quantity exactly as recorded (the
  migration only adds columns); new writes cannot add such rows. A data
  audit/backfill is a separate operational decision.
- **`rate_basis` is recorded free text**, not a verified instrument
  registry entry — confirmation is attributable, not independently checked.
  Verifying the basis against the instrument belongs with policy/authority
  scope work (PR-11/38 family).
- **Interval source** is carried via the existing `measurement_source`
  field; a dedicated window-source column was not introduced.
- **Local reporting day remains IST-fixed** (`local_reporting_day`, PR-35
  fixture semantics); the captured `time_zone` is validated and retained
  but reporting-period derivation per arbitrary zones is future work.
- **No magnitude cap** on litres (deliberate — see ADR 11): Decimal is
  exact at any scale, and the PRD bounds precision, not magnitude.
