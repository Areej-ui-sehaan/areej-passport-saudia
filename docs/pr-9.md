# PR 9 — Custody audit (PR-09)

**Requirement IDs:** PR-09 · **Acceptance:** PRD §05 PR-09 row ("record
sample ID, parent or split relationship, batch revision, collection actor,
location reference, source time, custodian, seal reference if provided,
handoff parties, receipt, storage record reference and final disposition"
— "create two split IDs; one has a sender assertion only, the second is
fully acknowledged; the first remains unresolved and any applicable
completeness check fails"), plus the §05 custody transition rules and the
§04 field contract (`custody.exceptions`) ·
**Delivery-plan iteration:** §12 Iteration 4 — audit pass over the custody
slice first delivered in PR 2 ·
**Planning:** [`docs/what-and-why/03-custody-evidence.md`](what-and-why/03-custody-evidence.md)
(as amended), [`14-custody-receipt-binding.md`](what-and-why/14-custody-receipt-binding.md)

> Scope guard: PR-09 was nominally implemented in PR 2 (`create_sample`,
> `record_handoff`, `accept_handoff`, `custody_completeness`). This
> iteration audits that slice against the §05 transition rules and fixes
> the receipt-integrity defects found; the registry shape, routes and the
> sender-only-vs-acknowledged acceptance behaviour are preserved.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/custody.py` (rewritten, 414 lines) | Server-derived sender/recorder identities; acceptance bound to the offer's named recipient with sender self-acceptance refused; terminal receipts (`denied`/`broken` require ref + enumerated reason and mark the sample disputed); latest-handoff-governs completeness in insertion order; registry-wide receipt-reference uniqueness; duplicate pending-offer refusal; sealed-revision immutability; future `source_time` refusal; custodian transfer on acceptance; new `record_final_disposition` transition |
| `app/schema_pr09.py` + `app/db.py` | Additive columns via the ADR 11 `_ensure_columns` migration: `samples.storage_ref`; `custody_handoffs.sender_person_id`, `accepted_by_person`, `received_at`, `receipt_reason` |
| `app/http_api.py` + `app/http_pr09.py` | `POST /v1/samples/{id}/final-disposition`; `storage_ref` on sample creation; `receipt_reason` on receipts; `/health` release → `pr-9` |
| `tests/test_pr09_custody.py`, `tests/test_http_pr9.py` | 22 new tests (211 total) |

### Defects found by the audit (each covered by a failing-first test)

1. **Sender could assert their own receipt.** An `org_admin` (holds both
   `custody_handoff` and `custody_accept`) accepted their own offer. The old
   test passed only because the preparer role lacks the accept grant.
   → `HANDOFF_SELF_ACCEPTANCE` (403) whenever acceptor == sender person.
2. **Sender spoofing.** Client-supplied `sender_org` was stored verbatim.
   → Server-derived from the authenticated actor (the parameter remains for
   contract compatibility and is ignored); `sender_person_id` recorded.
3. **Acceptance not bound to the offer.** Offers naming a person/org were
   accepted by anyone with the grant. → Named recipients enforced
   fail-closed (`WRONG_RECIPIENT` 403): person ID binds to that person, org
   ID/`recipient_org` to the acceptor's org, free-text recipient additionally
   requires a matching `recipient_org`. Unbound legacy offers behave as in
   ADR 03 (grant-checked, non-sender), so PR-2 flows are unchanged.
4. **Receipts were rewritable.** A denial could be flipped to accepted;
   bare denials needed no ref or reason. → Receipts are terminal
   (`HANDOFF_RECEIPT_FINAL`; identical replay idempotent, legacy
   `HANDOFF_ALREADY_ACCEPTED` kept); `denied`/`broken` require a receipt
   reference and an enumerated `receipt_reason`, and set the sample
   `status='disputed'`. Corrections travel as a new offer — the disagreement
   stays in the history.
5. **Completeness ignored later breakage, and ordering was random.**
   Any-accepted logic reported `complete` after a later broken receipt;
   handoffs ordered by `created_at, id` scrambled same-second offers.
   → Latest handoff in insertion order (`created_at, rowid`) governs;
   denied/broken latest → `CUSTODY_NOT_ACCEPTED` with the reason.
6. **Duplicate identifiers.** One `acceptance_ref` could acknowledge many
   samples; duplicate pending offers to the same recipient were silent.
   → `DUPLICATE_RECEIPT_REF` (checked inside the transaction; the per-sample
   unique index is a backstop mapped to the same error) and
   `DUPLICATE_HANDOFF_OFFER`.
7. **Sealed revisions mutated.** Handoffs/receipts could land after sealing,
   desynchronising the custody summary inside the sealed manifest.
   → `require_unsealed` on offers, receipts and dispositions
   (`REVISION_SEALED`), matching sample creation.
8. **Time inconsistency accepted.** `source_time` in 2099 recorded fine.
   → Future source times refused (`TIME_INCONSISTENT`); receipt time and
   recorder are server-derived (`received_at`, `accepted_by_person`).
9. **Missing PR-09 fields.** No `storage_ref`; `custodian` never transferred;
   `final_disposition` settable at creation pre-receipt; sample `status`
   never moved. → `storage_ref` recorded at creation; custodian transfers
   to the accepting person on receipt; `final_disposition` at creation is
   refused (`FINAL_DISPOSITION_EARLY`) and gains a dedicated
   post-receipt transition that closes the sample
   (`FINAL_DISPOSITION_BEFORE_RECEIPT`, `SAMPLE_CLOSED` thereafter).

## Acceptance trace (PRD §05)

- Two split IDs under one parent: split A sender-assertion only, split B
  fully acknowledged → completeness `complete=false`, unresolved = [A]
  only, blocker `UNRESOLVED_CUSTODY_HANDOFF`; the policy `CUSTODY_COMPLETE`
  check reports `unknown` (never a pass) with A as its actual input.
- Every PR-09 field is recordable and preserved: server sample ID,
  parent/split link (same-revision enforced), batch revision binding,
  collection actor (required), location reference, source time (required,
  offset-bearing, not future), custodian (creation value, then recipient on
  transfer), seal ref if provided, handoff parties (server-derived sender,
  named intended recipient, recorder), receipt (ref + reason + server
  time), storage reference, final disposition (post-receipt transition).

## Verification

- 22 new tests (19 domain incl. policy integration and a real seal-flow
  refusal, 3 HTTP); full suite **211 tests OK**; `py_compile` clean.
- The original audit probe re-run: self-acceptance 403, sender spoof
  neutralised, wrong-party acceptance 403 (person- and org-named), bare
  denial refused at the first missing basis.
- No legacy test fixtures changed: unbound-offer flows (PR-2 HTTP, PR-3
  policy sender-only block) behave exactly as before; only health markers
  moved `pr-8` → `pr-9` (PR4–PR8 HTTP tests).

## Known limitations

- A named external lab must exist in the registry (person/org) to accept;
  free-text recipient + matching `recipient_org` is the supported external
  path. Unbound offers remain possible for legacy clients, recorded with
  their sender/recorder — the pilot's documented trade-off.
- `custody.exceptions` (reason/status/resolver across revisions) is
  realised as the terminal receipt record + disputed sample status +
  per-revision completeness blocker; the sample history stays queryable
  under its own revision. A first-class exception case entity is PR-12/13
  follow-up territory.
- `http_api.py` is at 995 lines — the next router addition must extract a
  handler block into a mixin module (the `http_pr07/08/09` seam exists).
