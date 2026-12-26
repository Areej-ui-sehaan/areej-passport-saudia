# ADR 09 — Execution reports, reconciliation, follow-up, disputes (PR-20–23)

**Context.** PR-20: factual execution reports are accepted even with no (or an
expired) authorisation — flagged as exceptions with incident review, never
converted into approval. PR-21: opening stock balances against network
quantity, documented changes, in-transit, accepted delivery, internal use,
retained residual and unexplained difference within an authorised tolerance;
missing destination evidence blocks complete closeout. PR-22: follow-up
windows under utility-approved definitions; declined-with-no-execution is
“No exposure under proposed route”, a missing report is “Unknown”, never
“No impact”. PR-23: either party may dispute an assertion; signed facts are
preserved, counterstatements and independent review are recorded, and an
amended report reopens a closed record without rewriting its closeout.

**Alternatives considered.**
1. *Derive closeout solely from transport receipts.* Rejected: network-route
   movements are reported actuals, not tanker receipts; executions must be
   first-class observations cross-checked against the transport ledger.
2. *One mutable closeout row.* Rejected: §09/§12 require immutable snapshots —
   a later amendment reopens review while the old closeout keeps its original
   time and blockers.
3. *Dispute as a status flag.* Rejected: a dispute is a record with
   challenger, counterstatement, evidence and an *independent* reviewer;
   the challenged assertion stays readable underneath.

**Decision.**
- `execution_reports` are append-only observations (actual litres canonicalised
  via `quantities`, unit/basis/operator/point/source/deviations). Flags are
  computed at record time against the relied decision window/holds/quantity
  (`WITHOUT_AUTHORISATION`, `OUTSIDE_AUTHORISED_WINDOW`, `DURING_HOLD`,
  `EXCEEDS_AUTHORISED_QUANTITY`) and any flag raises incident review. Duplicate
  source refs are idempotent no-ops; conflicting replays are refused (§18).
- `closeout_runs` are immutable snapshots with mutually exclusive buckets
  (network executions / off-site accepted+in-transit from the PR-36 ledger /
  internal use / observed retained, with returned material identified inside
  retained), unexplained difference vs an explicit authorised tolerance basis,
  and blockers (unknown opening, open trips, unobserved retained, beyond
  tolerance, network cross-check mismatch). `exception_closed` is available
  only under an approved procedure and never counts as complete.
- Follow-up assignments bind a utility-approved definition ref; outcomes are
  immutable rows (corrections supersede, never edit). Absence of a report
  computes “Unknown”; the no-exposure string is produced only when a declined
  decision and zero executions are both on record.
- Disputes keep challenger, counterstatement, attached evidence ids and an
  independent reviewer (≠ challenger); resolving never mutates the challenged
  signed fact. Reopening a closed record creates the dispute, notifies both
  owners (recorded on the row), links a fresh review task, and leaves the old
  closeout run intact — status then reports the disposition as disputed.

**Consequences.** The B-047 identity (4,500 network + 6,800 accepted + 200
returned-in-retained + 500 retained = 12,000) reconciles from independent
ledgers in Iteration 6, and Iteration 7's export can replay executions,
closeouts, follow-ups and disputes as separate histories.
