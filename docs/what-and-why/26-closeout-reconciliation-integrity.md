# ADR 26 — Closeout reconciliation integrity and extraction (PR-21)

**Status:** accepted · implemented (400 tests) · **PR:** PR-21 (audit of
the iteration-6 closeout slice, extracted from `app/actuals.py` to
`app/closeout.py`) ·
**Amends:** ADR 09

## Context and problem

PRD §09 PR-21: *"Balance opening stock, documented changes, network
quantity, in-transit amount, accepted delivery, internal use, residual and
unexplained difference. Track the supporting receipt and authorised
tolerance basis."* Acceptance: a partial movement leaves an explicit
remaining amount; missing off-site evidence blocks complete closeout.

The iteration-6 balance core is sound (legacy-pinned B-047 identity:
4,500 network + 6,800 accepted + 700 retained = 12,000; missing receipt
blocks; duplicate receipts never double-count). A 10-scenario probe found
integrity defects in the inputs and edges:

1. **Crashes on malformed tolerance.** `tolerance_percent="5%"` or `True`
   raises unhandled `decimal.InvalidOperation` — a 500 with a stack-frame
   flavour instead of a validation error at the boundary.
2. **Blind revision storage.** A `revision_id` from another batch — or a
   ghost — is stored verbatim on the closeout run.
3. **Sourceless retained override.** Supplying `retained_observed_litres`
   without `retained_source_ref` completes a closeout on an amount
   nothing supports — §09 asks us to track the supporting receipt.
4. **Documented changes double-count.** The same 500 L reported as a
   `DOCUMENTED_CHANGE` execution *and* as the direct input summed to
   1,000 L, corrupting the residual. Worse, `documented_change_basis_ref`
   was accepted by the API and then dropped on the floor — never stored.
5. **Classification by substring.** A consignment whose free-text
   `movement_basis` merely mentions "NETWORK" ("Off-site via NETWORK
   partner yard") classified as network, suppressing the
   `OFFSITE_DESTINATION_EVIDENCE_MISSING` blocker — precisely the
   acceptance path.
6. **Exception close on a clean balance** produced `EXCEPTION_CLOSED`
   (not complete) with zero blockers: the exception mechanism mislabels a
   sound record instead of refusing to be invoked.
7. **Ghost exception acceptor** stored unresolved.
8. **Retained "latest" picked by random ID.** Same-instant retained
   observations tied on timestamps and fell to string-ID order.

Confirmed-correct pins: negative tolerance refused by the quantity
parser; network/off-site cross-check mismatches block; duplicate
receipts never double-count; partial remaining stays explicit.

## Alternatives considered

1. *Keep closeout in `actuals.py`.* Rejected: ADR 25 deferred the split
   to this PR; at 682 lines with two responsibilities (observations vs
   accounting snapshots) the seam is overdue. Execution helpers are
   publicised (`parse_amount`, `optional_amount`, `effective_executions`)
   and closeout consumes them — one direction of dependency.
2. *Documented-change input overrides executions (like retained).*
   Rejected: silently discarding recorded executions is worse than
   refusing ambiguity. One channel per closeout: executions xor direct
   input, with a basis ref required for the input channel.
3. *Classify consignments by batch route.* Rejected: a batch legitimately
   runs both network and off-site movements (the B-047 identity), so
   route cannot discriminate per consignment. Prefix conventions on the
   dispatch reference / basis text are the existing system contract
   (seeded `D-NET-1`); tighten them rather than invent a column the
   transport ledger (PR-36 territory beyond §08/09 scope here) does not
   have.
4. *Allow exception close with no blockers but outcome COMPLETE.*
   Rejected: recording an exception acceptor on a sound record creates
   accountability theatre; refusing forces the honest COMPLETE.

## Decision

**Extraction.** Closeout moves to `app/closeout.py` (`create_closeout`,
`get_closeout`, `list_closeouts`); `actuals.py` keeps execution reports
and publicises `parse_amount` / `optional_amount` /
`effective_executions`. HTTP handlers, router lambdas, the seed and the
legacy tests call `closeout.*`.

**Integrity fixes in `app/closeout.py`:**

- **Tolerance percent validated:** booleans and non-numeric values refuse
  with a field validation error; negative percent already refused.
- **`revision_id` must belong to the batch** (concealed 404 otherwise),
  matching the execution-report rule.
- **Retained override needs its source:** direct `retained_observed`
  input without `retained_source_ref` refuses `MISSING_BASIS`.
- **Documented changes are single-channel:** direct input plus
  `DOCUMENTED_CHANGE` executions refuses `DOCUMENTED_CHANGE_AMBIGUOUS`;
  the input channel requires `documented_change_basis_ref`, now stored
  on the run (additive column via `schema_pr21.CLOSEOUT_RUN_COLUMNS`)
  and folded into the digest.
- **Classification by prefix:** NETWORK only when the dispatch reference
  starts `D-NET` or the movement basis starts `NETWORK`; everything else
  is off-site, so missing destination evidence blocks as §09 requires.
- **Exception close requires blockers:** with a clean balance it refuses
  `EXCEPTION_CLOSE_UNNECESSARY`; with blockers it behaves as before
  (`EXCEPTION_CLOSED`, never counts as complete, acceptor recorded).
- **Exception acceptor resolves** via `auth.resolve_party_refs`.
- **Retained latest is insertion-latest:** selection sorts by
  (ended-or-started, created_at) over the insertion-ordered effective
  list — no random-ID tiebreak.

## Consequences and failure modes

- Closeout inputs fail fast at the boundary with field errors instead of
  crashes or silently corrupted balances; the digest now binds the
  documented-change basis too.
- Clients that mixed documented-change channels must pick one; the
  refusal names the ambiguity rather than guessing.
- Off-site consignments can no longer hide in the network bucket by
  mentioning it in free text; the seeded network convention
  (`D-NET-*`) is unchanged, so existing balances are unaffected.
- `actuals.py` drops to ~360 lines (execution only); `closeout.py`
  ~330. Amend-after-closeout dispute reopening (PR-23) reads
  `closeout_runs` directly and is unaffected.
