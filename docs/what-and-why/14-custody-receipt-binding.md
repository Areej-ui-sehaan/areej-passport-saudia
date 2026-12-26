# ADR 14 — Custody receipt binding, terminal receipts and latest-governs completeness (PR-09 audit)

**Context.** PR-09 (PRD §05) requires the split-sample registry to record:
sample ID, parent/split relationship, batch revision, collection actor,
location reference, source time, custodian, seal reference if provided,
handoff parties, receipt, storage record reference and final disposition.
Acceptance: two split IDs — one sender-assertion only, one fully
acknowledged; the first stays unresolved and any applicable completeness
check fails. The transition rules add: *a transfer offer names the intended
recipient and asset; acceptance references exactly that offer; a denial,
broken link, time inconsistency, duplicate identifier or unresolved
identity creates a discrepancy record; no party can assert another party's
receipt; a documented external receipt has an identified recorder and a
separate source.* The field contract adds `custody.exceptions`
(enumerated reason, status, resolver): a mandatory disputed or missing
handoff remains visible across revisions.

ADR 03 built the slice (PR-2): `samples` + `custody_handoffs`, pending until
an `acceptance_ref` is recorded. A PR-09 audit probe (FARAH = EPC
`org_admin`, who holds both `custody_handoff` and `custody_accept`) verified
these defects against the PRD text:

1. **Self-acceptance.** An org-admin sender accepted their own handoff —
   asserting another party's receipt. The pre-existing test
   (`test_sender_cannot_acknowledge_own_handoff`) only passed incidentally
   because the preparer role lacks `custody_accept`; the identity rule was
   never enforced.
2. **Sender spoofing.** `sender_org` was client-supplied and stored verbatim
   (an EPC actor could record `ORG-UTIL-DEMO` as sender).
3. **Unbound acceptance.** An offer naming `PER-MEERA-DEMO` / `ORG-UTIL-DEMO`
   was accepted by an EPC admin and by a different utility person. Acceptance
   did not reference the offer's intended recipient at all.
4. **Non-terminal receipts.** A `denied` receipt could be flipped to
   `accepted` afterwards (and bare denials needed no ref or reason), so party
   disagreement could be rewritten away.
5. **Any-accepted completeness.** A sample accepted once and then broken on
   the next handoff still reported `complete: True`. Handoff ordering was
   also `created_at, id` over random UUIDs — effectively random within one
   second (probe: offer3 listed between offer1 and offer2).
6. **Duplicate identifiers.** The same `acceptance_ref` could acknowledge
   two different samples (`UNIQUE` was per-sample only), and duplicate
   pending offers to the same recipient were accepted silently.
7. **Sealed-revision mutation.** Handoffs and receipts could be recorded
   against a sealed revision, retroactively changing the custody summary
   inside a sealed submission manifest.
8. **Time inconsistency.** A `source_time` in 2099 was accepted.
9. **Missing PR-09 fields.** No `storage_ref` existed; `custodian` was a
   static creation-time string that never transferred on receipt;
   `final_disposition` could be declared at creation, before any receipt,
   and `samples.status` never moved.

**Considered alternatives.**

1. *Require intended-recipient binding on every offer (refuse unbound
   offers).* Rejected as unnecessarily breaking: PR-2 era clients (and the
   demo UI flow) record offers without naming a recipient, and the PRD
   acceptance scenario (sender-only vs acknowledged) does not depend on
   binding. Instead, binding is enforced exactly when the offer names a
   recipient — fail-closed where the offer speaks, permissive only for
   genuinely unbound legacy offers (still grant- and sender-checked).
2. *Allow correcting a mistaken denial by flipping the receipt.* Rejected:
   it destroys the preserved disagreement the PRD explicitly protects
   ("Preserve each party's assertions, including missing receipts and
   disagreement"). Corrections are a *new* offer; the chain history keeps
   both assertions.
3. *Global `UNIQUE(acceptance_ref)` via table rebuild.* Rejected: SQLite
   cannot add a unique constraint in place; the check inside the write
   transaction (single-writer `Store.tx()`) gives the same guarantee
   without a table rebuild, and the existing per-sample unique index stays
   as a backstop. `IntegrityError` from that backstop is mapped to the same
   `DUPLICATE_RECEIPT_REF` validation error rather than leaking a 500.
4. *Make `custodian`/`location_ref`/`storage_ref` mandatory at capture.*
   Rejected: a sample in transit legitimately has no storage record yet,
   and mandatory-at-capture would refuse the physical-world fact instead of
   recording it. Capture records what is known (collection actor and source
   time — already mandatory — plus seal/storage refs when provided);
   mandatory-completeness is the policy layer's job (PR-12 `CUSTODY_COMPLETE`
   rule scores `unknown`, never a silent pass). What *is* enforced at
   capture is coherence: no future source times, no final disposition
   before receipt.
5. *Client-supplied receipt timestamps.* Rejected: a party backdating its
   own receipt is exactly the time inconsistency the PRD names. Receipt
   time is server-derived (`received_at`), recorded with the acceptor's
   person/org — the "identified recorder".
6. *Let custody events land after sealing, as actuals do (PR-08 transport
   precedent).* Rejected for custody: a sealed submission's manifest embeds
   the custody completeness summary, so a post-seal receipt would silently
   desynchronise the manifest from the live registry. Corrections belong to
   a successor revision, as with declarations (PR-07).

**Decision.**

- **Parties are server-derived.** `record_handoff` stores
  `sender_person_id`/`sender_org` from the authenticated actor (client
  `sender_org` ignored). Terminal receipts store `accepted_by_person`,
  the actor's org, `received_at` (server time) and `receipt_reason`.
- **Acceptance binds to the offer.** The acceptor must not be the sender
  person (`HANDOFF_SELF_ACCEPTANCE`, 403). When the offer names a recipient
  it is enforced fail-closed: a person ID must be the acceptor; an org ID
  (`recipient_org` or an org-valued `intended_recipient`) must be the
  acceptor's acting org; a free-text `intended_recipient` additionally
  requires a matching `recipient_org` (an unresolvable name cannot silently
  pass — `WRONG_RECIPIENT`, 403). Unbound offers (no recipient named) keep
  the ADR 03 behaviour: any `custody_accept` holder other than the sender.
- **Receipts are terminal.** `pending → accepted|denied|broken` only.
  Replay of an identical acceptance by the same acceptor is idempotent;
  anything else against a terminal receipt is `HANDOFF_RECEIPT_FINAL`
  (accepted-under-different-ref keeps the legacy `HANDOFF_ALREADY_ACCEPTED`).
  `denied`/`broken` require an acceptance/receipt reference *and* an
  enumerated `receipt_reason` — the discrepancy record. The sample's status
  becomes `disputed` on denial/breakage and returns to `open` on a new
  offer.
- **Latest receipt governs completeness.** Handoffs are ordered by
  insertion (`created_at, rowid`). A sample is resolved iff its latest
  handoff is `accepted`; pending latest → `UNRESOLVED_CUSTODY_HANDOFF`,
  denied/broken latest → `CUSTODY_NOT_ACCEPTED` (with the reason), no
  handoffs → `CUSTODY_HANDOFF_MISSING`. The PRD acceptance behaviour is
  unchanged (sender-only split unresolved, acknowledged split resolved),
  but a later breakage now correctly re-opens the sample, and a re-dispatch
  after denial can close it again with the denial preserved in history.
- **Duplicate identifiers refuse.** An `acceptance_ref` may acknowledge at
  most one handoff in the registry (`DUPLICATE_RECEIPT_REF`), checked
  inside the transaction. A second pending offer for the same sample to the
  same recipient is `DUPLICATE_HANDOFF_OFFER`.
- **Sealed revisions are immutable for custody.** `record_handoff`,
  `accept_handoff` and the disposition transition all call
  `cases.require_unsealed` (creation already did).
- **Time consistency.** `source_time` in the future is refused
  (`TIME_INCONSISTENT`). Receipt ordering is server-side by construction.
- **PR-09 fields completed.** `samples.storage_ref` (new column, additive
  migration via `schema_pr09.py` + `_ensure_columns`, the ADR 11 pattern)
  is recorded at creation. On accepted receipt the sample's `custodian`
  transfers server-side to the accepting person. `final_disposition` leaves
  creation (non-empty at creation → `FINAL_DISPOSITION_EARLY`) and gains a
  dedicated transition, `record_final_disposition`: it requires the latest
  receipt to be accepted (`FINAL_DISPOSITION_BEFORE_RECEIPT`), an unsealed
  revision, and sets `status='closed'` in the same transaction as the audit
  event; handoffs against a closed sample are refused (`SAMPLE_CLOSED`),
  and re-recording the same disposition is an idempotent replay.

**Consequences / second-order impacts.**

- The PRD §05 acceptance scenario and all PR-2 flows are unchanged for
  unbound offers; every tightening fires only where the offer/fact speaks
  (named recipient, terminal receipt, sealed revision, duplicate ref,
  future time, early disposition). Existing tests needed no fixture changes
  except health markers.
- A named external lab must exist as a person/org in the registry to accept
  (free-text recipient + `recipient_org` match is the supported path);
  unnamed external receipts remain possible on unbound offers, recorded
  with their recorder — the documented pilot limitation.
- Denied-then-redispatched samples carry both assertions forever; a
  reviewer sees the disagreement instead of a rewritten single receipt,
  which is the PRD's intent ("remains visible across revisions" — via the
  sample history and the predecessor revision's own completeness view).
- Policy evaluation (`CUSTODY_COMPLETE`) needs no change: latest-governs
  flows through `custody_completeness`, and a denied/broken latest receipt
  yields `unknown` with the unresolved sample IDs, never a pass.
- Custodian transfer overwrites the creation-time free-text custodian with
  the accepting person ID; the creation value remains visible in the
  `SAMPLE_CREATED` audit payload era (event payloads are unchanged, but the
  live field now answers "who holds it now", which is the field's job).

**Failure modes.** Cross-org reads stay concealed 404s (unchanged
`require_sample_access`). All new refusals are 422s with stable codes
except the two identity refusals (403), matching the existing
grant-failure contract. The idempotent-accept replay now resolves outside
the write transaction instead of reading mid-transaction.
