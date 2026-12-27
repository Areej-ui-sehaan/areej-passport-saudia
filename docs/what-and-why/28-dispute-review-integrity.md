# ADR 28 — Dispute review integrity (PR-23)

**Status:** accepted · implemented (427 tests) · **PR:** PR-23 (audit of
the iteration-6 dispute slice, `app/disputes.py`) · **Amends:** ADR 09

## Context and problem

PRD §09 PR-23: *"Allow either party to challenge an assertion, add
evidence, preserve previously signed facts, record the counterstatement
and assign independent review. Reopen a closed record when a report is
amended. Retain the old closeout with its original time, link the new
review and notify both owners."*

The core is right and legacy-pinned: challenging the latest closed
closeout reopens the record while the old closeout row (outcome, digest,
timestamp) is untouched; both owners are notified; the challenger can
neither review nor resolve; amending a report after closeout creates a
linked dispute. A 12-scenario probe found the surrounding integrity
missing:

1. **Ghost parties everywhere** — challenger, reviewer (create and
   assign), and their orgs were stored without resolution (ADR
   21/23/24 pattern).
2. **Challenger spoofing defeats independence.** The recorded challenger
   was caller-supplied, unchecked against the actor. An officer could
   open a dispute "as" someone else and then resolve it themselves,
   because every independence check compares against the spoofed id.
3. **Blind linkage** — ghost/foreign `revision_id` and foreign
   `closeout_run_id` were stored on the dispute.
4. **Reviewer independence was one-sided.** Only "reviewer ≠ challenger"
   was enforced; the challenged record's own owner could be assigned to
   review their own record.
5. **The challenger could not withdraw their own dispute** — the generic
   challenger-cannot-resolve rule also blocked the harmless withdraw
   outcome, and would have required `dispute_review`, which challengers
   (preparers) do not hold.
6. **`evidence_kinds` as a string** was iterated character by character
   (`"receipt"` stored kind `"r"`); duplicate evidence refs were stored
   repeatedly.
7. **Counterstatement overwrite** — recording a further counterstatement
   silently replaced the challenger's signed statement in the row (the
   original survived only in the event log).
8. **Ordering by random id** — same-second disputes/evidence listed out
   of insertion order.

Confirmed-correct pins: latest-closed target reopens and preserves the
closeout snapshot; older closed target does not reopen; decision-target
notifies responsible owner + decision recorder; self-notification when
the challenger is an owner (legacy expects both owners listed);
amend-after-closeout creates a linked dispute per amendment, retaining
the old closeout; assertion targets are free references (required
non-empty).

## Alternatives considered

1. *Record caller-supplied challenger after resolution.* Rejected: the
   session actor is the only trustworthy identity (ADR 19/20 pattern);
   a supplied mismatch is a client error to surface.
2. *Append counterstatements as separate rows.* Rejected: no schema
   change is warranted; appending to the statement text preserves both
   statements in the record itself, with each addition event-logged.
3. *Forbid reviewer reassignment.* Rejected: correcting a mistaken
   assignment is an administrative need; every assignment is
   event-logged, and only the currently assigned reviewer can resolve.
4. *Exclude the challenger from notifications.* Rejected: legacy pins
   both owners notified even when the challenger is one of them; the
   notification is a durable record fact, not a delivery attempt.

## Decision (in `app/disputes.py`)

- **Identity is the actor.** Supplied `challenger_person_id` /
  `challenger_org_id` must match the actor when present
  (`CHALLENGER_MISMATCH`); the recorded challenger is the actor.
- **Parties resolve** via `auth.resolve_party_refs`: challenger org,
  independent reviewer person/org at create and at assign.
- **Reviewer independence is two-sided:** reviewer ≠ challenger and
  reviewer ≠ owner of the challenged record (reporter / recorder /
  closeout creator), both `REVIEWER_MUST_BE_INDEPENDENT`.
- **Linkage binds:** `revision_id` and `closeout_run_id` must belong to
  the batch (concealed 404). Reopening requires the linked run to be
  the latest **and** closed (COMPLETE/EXCEPTION_CLOSED); older or
  blocked links are stored without reopening.
- **Withdrawal is the challenger's right:** outcome `withdrawn` by the
  challenger requires only `dispute_open`; all other outcomes keep the
  `dispute_review` + assigned-reviewer regime.
- **Evidence lists are typed:** `evidence_refs`/`evidence_kinds` must be
  lists (`VALIDATION_FAILED`); a ref already on the dispute refuses
  (`DUPLICATE_EVIDENCE`).
- **Counterstatements append**, never overwrite.
- **Insertion order:** dispute and evidence listings gain `rowid`
  tiebreaks.

## Consequences and failure modes

- A dispute's challenger, reviewer and linked closeout/revision are
  always real rows of this batch; independence checks compare against
  facts, not claims.
- The amendment-after-closeout flow (the acceptance path) is unchanged
  in shape: successor report, retained closeout, linked dispute, both
  owners notified — now with a challenger who cannot be impersonated
  and who can withdraw their own challenge.
