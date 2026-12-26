# PR 2 — Cases, custody, lab evidence & transport (second engineering iteration)

**Requirement IDs:** PR-05 – PR-10, PR-35, PR-36, PR-37 ·
**Acceptance:** A16, A17, A18 (plus the PR-05…PR-10 per-requirement criteria) ·
**Delivery-plan iteration:** §12 Iteration 4 ("case identity") ·
**Planning:** system map and ADRs in [`docs/what-and-why/`](what-and-why/)

> Interpretation: as with PR 1, "PR 2" is the second engineering iteration in
> the delivery plan sequence, not a GitHub pull-request number. This iteration
> implements **only** the prescribed Iteration-4 scope on top of the PR-1
> identity/authority slice. Signing/countersignature (PR-14–19), stops/scope
> holds (PR-17–23), exports/archive (PR-24–28) and load/ops (PR-29–32) are
> deliberately **not** built here.

## What this PR builds

The same dependency-free Python 3.11 modular monolith, extended along natural
domain seams (all files ≤ 1000 lines; target 200–500 achieved except the thin
HTTP router at ~670):

| Module | Responsibility |
| --- | --- |
| `app/cases.py` | PR-05 batch/revision identity + verified-context assets, PR-06 quantity capture, PR-07 declarations, PR-08 split lineage (`remaining_parent_volume`, reserve-once splits) |
| `app/quantities.py` | PR-06/PR-35 pure unit/time rules: Decimal canonical litres, Indian grouping, rate-vs-volume gating, IST reporting days |
| `app/custody.py` | PR-09 samples (parent/split), sender-assertion handoffs, recipient acknowledgement, completeness check |
| `app/evidence.py` | PR-10 immutable evidence versions + diffs, PR-37 lab certificates/scopes, independent scope verification, mandatory-evidence gate |
| `app/transport.py` | PR-36 consignments, idempotent destination receipts, separate waste documents, reconciliation identity |
| `app/db.py` | Extended schema (PR-2 relations append to the PR-1 slice); journal shape unchanged |
| `app/auth.py` | PR-2 actions added to role maps (`batch_*`, `custody_*`, `evidence_*`, `transport_*`); commit-time `check_action` recheck reused |
| `app/http_api.py` | New `/v1` routes for batches, revisions, quantities, declarations, splits, samples/handoffs, evidence files, lab certificates, consignments/receipts, reconciliation |
| `app/seed.py` | Fictional B-047-style batch: 12 kL opening, 4.5 kL network delivery, 7 kL trip (6.8 accepted / 0.2 returned) → 0.7 kL site balance |

### Behaviour highlights

- **Case identity (PR-05):** server-generated `BAT-`/`REV-` IDs; project,
  facility, system/tank/valve/point IDs, source, physical boundary, purpose,
  responsible person and revision lineage are stored per revision. An asset
  label reused under a different facility in the same project raises
  `AMBIGUOUS_ASSET_BINDING` instead of silently binding — IDs resolve only
  inside their verified context.
- **Quantities (PR-06/PR-35/A16):** raw and normalised values are both kept.
  `12 kL == 12,000 L`; `1,20,000 L` round-trips through Indian grouping to
  `120 kL`; western grouping (`1,200,000`) is refused, never factor-of-ten
  "corrected". States `missing/zero/estimated/measured` stay distinct. A rate
  (`120 KLD`) can never be a volume: without an explicit proposed interval the
  comparison is rejected; with one day it derives exactly 120,000 L.
  `2026-10-07 16:40 IST == 11:10 UTC`, and a `00:10 IST` receipt belongs to
  its intended local reporting day (never a UTC-midnight reset).
- **Declarations (PR-07):** additive, product, supplier, versioned SDS, amount,
  source and completeness assertion per row. An `unknown` component stays
  visible and blocks completeness (`UNKNOWN_COMPONENT`); a `restricted`
  disclosure cannot satisfy a required check for a reviewer without access
  (`RESTRICTED_DISCLOSURE_INACCESSIBLE`).
- **Lineage (PR-08):** administrative and material revisions are distinct
  append-only rows. Splits reserve child volume from the parent opening once,
  inside `store.tx()`: re-reserving the same child → `CHILD_ALREADY_RESERVED`;
  exceeding the remainder → `REMAINDER_EXCEEDED`, before any row is written.
  A barrier-synchronised concurrency test proves two racing 7 kL reservations
  against a 12 kL parent yield exactly one winner.
- **Custody (PR-09):** two split samples — one sender-assertion only, one fully
  acknowledged — leave the sender-only sample unresolved and the completeness
  check failing. The sender cannot acknowledge its own handoff (403); the
  recipient's acceptance is idempotent by reference and conflicting replays
  are refused.
- **Evidence (PR-10):** files are immutable versions keyed by
  `(issuer, report_id, immutable_version)` digest. A corrected import is a new
  version linked via `supersedes_id`: both digests/results are preserved, a
  field-level diff is available, and the superseded version is flagged
  (`flagged_for_review`, audit `requires_decision_review`) for any decision
  already taken against it. Byte-identical re-import is a no-op; same-version
  different-bytes is refused. Quarantined files cannot be relied upon.
- **Lab verification (PR-37/A18):** certificates carry independent
  matrix/parameter/method scope rows and validity bounds. A valid certificate
  whose scope excludes the reported matrix **preserves the report but fails**
  the mandatory evidence test (`LAB_SCOPE_NOT_ESTABLISHED`); with no verified
  certificate at all the blocker is `MISSING_OFFICIAL_REFERENCE` — an ordinary
  custody split record can never satisfy a required official reference.
- **Transport (PR-36/A17):** `site_balance = opening − Σ accepted`
  (returns/rejections excluded — they never permanently left). Full B-047 wire:
  4.5 kL route-1 + 7 kL route-2 (6.8 accepted, 0.2 returned) reconciles a
  12 kL opening to **700 L**. A duplicate receipt slip is an idempotent no-op
  (conflicting reuse refused; over-declared receipts refused); missing
  destination proof leaves the trip `open`/tentative with explicit
  `in_transit_litres`; waste documents are recorded separately and never enter
  the volume identity (no double-counting). Unknown opening → `unknown_balance`,
  never a fabricated zero.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| PR-05 Case | `cases.create_batch/add_revision/set_assets` | `test_cases.TestCaseIdentity`, HTTP batch test |
| PR-06 Quantity | `cases.set_quantity` + `quantities` | `TestQuantityCapture`; A16 reject/derive cases |
| PR-07 Declaration | `cases.add_declaration/declaration_completeness` | `TestDeclarations` |
| PR-08 Lineage | `cases.split_batch/remaining_parent_volume` | `TestLineageSplits` incl. concurrency injection |
| PR-09 Custody | `custody.create_sample/record_handoff/accept_handoff/custody_completeness` | `test_custody_evidence_transport.TestCustody`, HTTP custody test |
| PR-10 Evidence | `evidence.record_evidence_file/diff_evidence_files/set_scan_status` | `TestEvidence` (preserve-both, diff, flag, dedupe/conflict) |
| PR-35 Units/time | `quantities.parse_volume/render_indian/derive_volume_from_rate/local_reporting_day` | `test_quantities` (A16) |
| PR-36 Transport | `transport.create_consignment/record_receipt/reconcile_batch` | `TestTransportA17` (700 L, duplicate no-op, open trip) |
| PR-37 Lab | `evidence.record_lab_certificate/verify_lab_scope/attest_evidence/mandatory_evidence_test` | `TestEvidence` (out-of-scope, expired, official-reference) |
| §17 contract / §14 journal | existing router/error shape; every PR-2 mutation appends a chained event | HTTP PR-2 tests; `verify_chain` assertions |

Run the suite (70 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py    # syntax gate (no linter is vendored)
```

## Run the demo

```bash
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # http://127.0.0.1:8000 (PORT overridable)
```

The seeded fixture now includes the fictional B-047 batch already reconciled
to a 0.7 kL site balance. API walk-through (dev mode):

```bash
TOKEN=$(curl -s -X POST localhost:8000/v1/dev/sessions -H 'Content-Type: application/json' \
  -d '{"person_id":"PER-ASHA-DEMO","acting_org_id":"ORG-EPC-DEMO","mfa_verified":true}' | \
  python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
BATCH=$(curl -s -X POST localhost:8000/v1/batches -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"project_id\":\"<PRJ id from /v1/projects>\",\"opening_litres_raw\":\"12 kL\",\"opening_state\":\"measured\"}")
curl -s localhost:8000/v1/batches/<BAT id>/reconciliation -H "Authorization: Bearer $TOKEN"
```

## Deliberately out of scope (later iterations)

Signing/countersignature and decision review workflow (PR-14–19, Iterations
5–6 — PR-2 only *flags* superseded-evidence decisions via the audit payload);
stops/scope holds and actuals/closeout (PR-17–23); policy engine/submission
(PR-11–13); export bundle/verifier and retention clocks (PR-24–28, PR-39);
accessibility/load/ops hardening (PR-29–32, Iteration 8). Evidence bytes are
represented by digest + metadata in this slice; the object-store byte service
arrives with its iteration (see ADR 03).

## Known limitations of this slice (honest list)

- **Single-node SQLite** remains the pilot store: `store.tx()` serialises
  writers (SQLite lock + funnel through one connection), which is what makes
  the split/receipt invariants atomic here. Horizontal writers need the
  Iteration-8 store work; the UNIQUE backstops already encode the invariants.
- **Evidence bytes are not stored** — `raw_digest` + `file_length` are the
  integrity boundary tested here; `raw_content` strings are hashed at import
  and discarded. Production uploads go to immutable object storage.
- **Unlinked evidence** (no batch revision) is visible to any authenticated
  actor in this pilot; revision-linked evidence inherits batch visibility.
  Tighten with the signing iteration's context rules.
- **Concealed-404 for PR-2 resources** reuses the PR-1 project-visibility gate
  (`accessible_project_or_404`); per-resource grant scoping beyond project
  visibility arrives with later iterations.
- Recipient-acknowledgement segregation (sender ≠ recipient) is enforced by
  role actions (`custody_accept`/`transport_receipt` are not preparer actions
  in their own organisation), not by a dedicated SoD policy engine (PR-11+).
