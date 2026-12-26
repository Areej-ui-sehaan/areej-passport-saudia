# PR 4 — Signed decision: status, holds, actuals and disputes (fourth engineering iteration)

**Requirement IDs:** PR-17 – PR-23 ·
**Acceptance:** A06 (concurrent stop + failed primary delivery), A07 (report
after expiry, diverted portion, omitted receipt, challenged completed
record), A19 (signed history independently verifiable) ·
**Delivery-plan iteration:** §12 Iteration 6 ("signed decision") ·
**Planning:** [`docs/what-and-why/08-status-and-holds.md`](what-and-why/08-status-and-holds.md),
[`09-actuals-and-disputes.md`](what-and-why/09-actuals-and-disputes.md)

> Scope guard: only Iteration-6 work is built here. Archive/export/retention/
> exit machinery (PR-24–PR-28, Iteration 7) and operations/localisation
> (PR-29–PR-32, Iteration 8) remain later iterations. The only export-shaped
> surface added is a creation-time status snapshot, which exists to prove
> PR-17's snapshot semantics — it is not an evidence package.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/status.py` | PR-17 computed current status (`HELD → UNVERIFIED → REFUSED_OR_DIVERTED → REVIEW_REQUIRED → CONDITIONS_OPEN → FUTURE → EXPIRED_OR_EXHAUSTED → EXTERNAL_AUTHORIZATION_ON_FILE`, or `INTERNAL_DISPOSITION_RECORDED`), all applicable reasons, last confirmation + source, four state histories, remaining allocation, direct-contact path, scope epochs + audit head + 30 s freshness window; creation-time snapshots |
| `app/holds.py` | PR-18 protective holds (batch/project/point/event-class/programme/authority scopes, original vs corrected scope, confirmation/issuer/acknowledgement as separate facts, field-cessation confirmations, documented releases) and PR-19 escalation notices (dispatch/delivery/acknowledgement/backup/formal-notice reconciliation as independent transitions) |
| `app/actuals.py` | PR-20 execution reports (flagged, never rewritten into approvals) and PR-21 immutable closeout runs balancing opening, network, in-transit, accepted delivery, internal use, documented changes, retained residual and unexplained difference against an authorised tolerance basis |
| `app/followups.py` | PR-22 utility-approved observation definitions, assignments, immutable outcomes with correction history; conservative derived outcomes ("No exposure under proposed route." / "Unknown", never "No impact" by absence) |
| `app/disputes.py` | PR-23 disputes: counterstatement, evidence, independent reviewer, both-owner notifications, closed-record reopening with the original closeout preserved |
| `app/signing.py` (extended) | §18 race guard: a covering hold committed first blocks positive signing/decision completion with `409 HOLD_ACTIVE` and an audited attempt; a signature committed first persists and current status turns HELD |
| `app/db.py` + `app/schema_iter6.py`, `app/auth.py`, `app/http_api.py` + `app/http_iter6.py`, `app/seed.py` | Iteration-6 relations and scope epochs; new role actions (`hold_*`, `escalation_record`, `execution_report`, `closeout_*`, `followup_*`, `dispute_*`); `/v1` routes; seeded verified decision + verbal stop + field confirmation + retained observation + complete closeout + open follow-up on the B-047-style demo batch |

### Behaviour highlights

- **Status (PR-17):** computed at read time from verified decisions for the
  exact revision, the current route assessment, policy currency, conditions,
  window `[from, to)` semantics and recorded actuals against the authorised
  quantity. At the exclusive end of the window both the detail view and a
  refreshed list show `EXPIRED_OR_EXHAUSTED`. A verified prohibition or any
  covering unresolved hold outranks every positive fact (`HELD` first), while
  source/clock/session/history problems yield `UNVERIFIED` with last-known
  restrictions preserved. Positive labels distinguish
  "Standing basis verified" from "Event-specific decision verified"; purely
  internal routes return `INTERNAL_DISPOSITION_RECORDED`, and a record with
  no confirmed route reaches neither positive status. Status never directs
  equipment operation; the approved direct-contact route rides along.
- **Holds (PR-18):** recording a verbal or written concern imposes the
  protective hold in the same transaction and queues a direct-contact
  escalation notice. Confirmation, issuer, effective time, corrected scope
  (original preserved), acknowledgement and field cessation are separate
  transitions. Uncertain scope flags the parent programme and keeps
  potentially covered cases blocked. A reporter without programme-wide
  permission is scoped down to the batch with the downgrade flagged — they
  may report a concern but cannot issue a programme-wide legal order.
  Clearing a mistaken concern needs documented utility review; a confirmed
  revocation release needs a linked *new verified* authority decision.
- **Signing race (PR-18/§18):** challenges snapshot the covering scope
  epochs; completion re-resolves covering holds. Hold-first → the positive
  completion is rejected (`409 HOLD_ACTIVE`, challenge stale, attempt
  audited, no signature minted). Signature-first → the signature persists
  and status becomes HELD. External-authorisation recording/verification is
  blocked the same way while a hold covers the scope.
- **Escalation (PR-19):** every required recipient gets its own notice and
  attempts are logged independently. E-mail `delivered` never sets
  acknowledgement; a failed primary delivery assigns the staffed backup and
  the case stays blocked; a support ticket is refused as acknowledgement
  (`SUPPORT_TICKET_NOT_ACK`); reconciliation records the formal-notice
  reference as its own transition.
- **Actuals (PR-20):** reports (start/end, actual litres canonicalised from
  the reported unit, basis, operator, receiving point, source record,
  deviations) are accepted with or without authorisation. Flags —
  `WITHOUT_AUTHORISATION`, `OUTSIDE_AUTHORISED_WINDOW`, `AFTER_EXPIRY`,
  `EXCEEDS_AUTHORISED_QUANTITY`, `DURING_HOLD` — raise incident review and
  are shown forever; nothing rewrites the historical decision. Duplicate
  source records are idempotent; conflicting replays are refused.
- **Reconciliation (PR-21):** closeout snapshots keep buckets mutually
  exclusive — network actuals cross-checked against the transport ledger by
  dispatch/receipt reference (matched amounts are never double-counted),
  off-site accepted/in-transit from `app/transport.py`, internal use,
  splits/documented changes, and the retained residual. The seeded identity
  balances exactly: 12,000 = 4,500 network + 6,800 accepted + 700 retained
  (with 200 returned inside retained), unexplained 0. A missing off-site
  receipt leaves an explicit in-transit amount and blocks complete closeout;
  a negative residual or a difference beyond the stated tolerance basis is a
  blocker. `EXCEPTION_CLOSED` requires an approved-procedure reference,
  names who accepted the uncertainty, and never counts as complete.
- **Follow-up (PR-22):** assignments bind utility-approved definitions;
  outcomes are immutable with correction chains. Declined + zero executions
  derives "No exposure under proposed route."; an absent report derives
  "Unknown" (even past the window, where it is also flagged overdue).
- **Disputes (PR-23):** either party challenges any assertion (execution,
  closeout, decision) with a counterstatement and evidence; the reviewer
  must differ from the challenger and resolve only when assigned. Disputing
  the latest complete closeout — or amending an execution report on a closed
  batch — reopens the record, notifies both owners, and leaves the original
  closeout (digest, time, blockers) untouched. Open disputes, retained
  obligations, future observations and legal holds persist independently of
  closure.

## Iteration 6 demonstration (seeded B-047-style fixture)

1. Verified external authorisation A-6 (fictional) for point P-2.
2. Reported 4,500 L network movement (`MOVEMENT_REPORTED`).
3. Verbal stop recorded as a batch protective hold; field cessation
   confirmed separately — reliance shows HELD while the decision history
   stays intact.
4. Off-site trip already in the transport ledger: 6,800 L accepted,
   200 L returned; 700 L retained observed at the source.
5. Closeout run balances 12,000 L with zero unexplained difference.
6. Follow-up assignment open with no report → derived outcome "Unknown".

The signing race is demonstrated in tests both ways (§18): stop during
countersignature → `409 HOLD_ACTIVE`, attempt audited, no signature;
countersignature first → signature persists, status HELD.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| PR-17 Status | `status.compute_status/list_statuses/create_snapshot` | `test_iteration6_status_holds.TestStatusPrecedence` (future, exclusive-end expiry in detail + list, conditions, refusal, standing/internal, snapshot supersession) |
| PR-18 Holds | `holds.record/confirm/acknowledge/correct/release_hold`, `record_field_confirmation` | `TestHolds`, `TestSigningRace` (both orders, audited attempt, decision blocked) |
| PR-19 Escalation | `holds.create_escalation_notice/record_escalation_attempt/acknowledge_escalation/reconcile_escalation` | `TestEscalation` (e-mail ≠ ack, failed primary → backup, support-ticket refused, formal reconciliation) |
| PR-20 Execution | `actuals.record_execution_report/amend_execution_report/record_incident_review` | `test_iteration6_actuals.TestExecutions` (after-expiry, no-auth, excess, duplicate/conflict) |
| PR-21 Reconcile | `actuals.create_closeout` over `transport` ledger | `TestCloseout` (B-047 identity, missing receipt blocked, beyond tolerance, exception close, duplicate slip) |
| PR-22 Follow-up | `followups.create_definition/assign_followup/record_outcome` | `TestFollowup` (no-exposure exact string, missing → Unknown, correction chain) |
| PR-23 Disputes | `disputes.create_dispute/add_evidence/assign_reviewer/resolve_dispute` | `TestDisputes` (reopen preserves closeout, both owners notified, independent reviewer, amendment-linked dispute) |
| §18 concurrency | scope epochs + hold-first/signature-first race | `TestSigningRace`, HTTP idempotent hold replay (`test_http_pr4`) |
| §12 four histories | `status._histories` | asserted in status/hold tests (passport/decision/reliance/disposition) |

Run the suite (122 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py
BATCH_PASSPORT_DEV_MODE=1 python3 -m app
```

## Routes added (`/v1`)

Status: `GET /batches/{id}/status`, `GET /statuses`,
`POST|GET /batches/{id}/status-snapshots` ·
Holds: `POST|GET /batches/{id}/holds`, `GET /holds/{id}`,
`POST /holds/{id}/confirm|acknowledge|correct-scope|field-confirmations|release` ·
Escalation: `POST|GET /holds/{id}/escalations`, `GET /escalation-notices/{id}`,
`POST /escalation-notices/{id}/attempts|acknowledge|assign-backup|reconcile` ·
Actuals/closeout: `POST|GET /batches/{id}/execution-reports`,
`GET /execution-reports/{id}`, `POST /execution-reports/{id}/amendments|incident-review`,
`POST|GET /batches/{id}/closeout-runs`, `GET /closeout-runs/{id}` ·
Follow-up: `POST|GET /followup-definitions`,
`POST|GET /batches/{id}/followup-assignments`, `GET /followup-assignments/{id}`,
`POST /followup-assignments/{id}/outcomes` ·
Disputes: `POST|GET /batches/{id}/disputes`, `GET /disputes/{id}`,
`POST /disputes/{id}/evidence|counterstatement|assign-reviewer|resolve`.

Release marker: `/health` → `pr-4`.

## Deliberately out of scope (later iterations)

PR-24–PR-28 archive/export/retention/exit and PR-29–PR-32
operations/localisation (Iterations 7–8). No valve is closed and no physical
cessation is confirmed by this system; statutory intimation duties (Water
Act §31, EP Act §9) remain with the site lead per the approved emergency
plan — the application only logs each recipient, attempt and response.

## Known limitations of this slice (honest list)

- **Single-node serialisation:** the §18 race is enforced by re-resolving
  covering holds inside `store.tx()` at commit time and by scope epochs on
  responses; there is no multi-node epoch consensus (same pilot store as
  PR-1…PR-3).
- **Status evidence is read-only:** `compute_status` reuses immutable check
  runs, assessments and decisions instead of minting fresh ones; a stale
  `REVIEW_REQUIRED` assessment is surfaced as a reason rather than silently
  refreshed.
- **Transport/execution matching is reference-based:** executions whose
  `source_ref` matches a dispatch/receipt reference are cross-checked
  against the ledger; unmatched off-site acceptance reports are counted
  with a warning, so a determined reporter can still mislabel a source —
  the audit chain makes that attributable, not impossible.
- **`check_action` fallback** (PR-1 semantics) still applies to the new
  actions on the seeded project via grants; per-case grant scoping tightens
  with Iteration 7's disclosure work.
- **No UI for holds/status** beyond the existing demo shell; field copy
  (§19) lands with Iteration 8 localisation.
