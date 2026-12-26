# ADR 19 — Review assignment and question integrity (PR-14)

**Status:** accepted · **PR:** PR-14 (audit of the PR-3 review slice,
`app/reviews.py`) · **Amends:** ADR 06 (submission/signing chain)

## Context and problem

PRD §07 PR-14: *"Assign the review, collect item-level questions,
distinguish missing evidence from substantive objections and preserve
resolution with actor and time."* Observable acceptance: *"Return a
single field. The preparer sees the reason, source clause and next
owner. The reviewer can compare both versions after resubmission."*

The PR-3 slice implements the shape (reviews + categorised questions +
resolution with actor/time) but none of the identity or completeness
invariants the acceptance text implies. A 14-scenario probe confirmed:

- **Assignment is unbound:** a nonexistent assignee, self-assignment,
  the preparer assigned as their own reviewer, an assignee/org mismatch,
  and garbage/date-only `due_at` values are all accepted; concurrent and
  retry assignments mint duplicate active reviews (3 rows after one
  legitimate assign + retry + second assignee).
- **Questioning is unbound:** any actor holding the `review_question`
  action (e.g. an org admin) can raise objections on a review assigned
  to someone else; questions may omit the field, the source clause and
  every next owner — exactly the three things the preparer must see;
  a lost-response retry duplicates the question; a question added to a
  *completed* review silently reopens it to `in_review`.
- **Resolution is unbound:** nothing in the domain prevents the asker
  resolving their own question, or a third party resolving an item
  owned by a named next owner. (Today the seed grant matrix incidentally
  refuses some of these with `OUT_OF_SCOPE`; that is accident, not
  design — a dual-role holder passes.)
- Reviews can be assigned to **superseded** revisions, minting fresh
  reviews of stale versions.

The reinforcing loop to break: loose identity at assignment/ask/resolve
points makes the audit trail (who asked, who owns, who resolved)
untrustworthy, which silently devalues the sealed packet downstream
(PR-15 signatures, PR-16 decisions) that reviews exist to protect.

## Decision

1. **Assignee resolves to a real, active person** with an active
   membership (mirroring `cases._validate_responsible_person`, PR-05);
   a supplied `assignee_org_id` must exist and be one of that person's
   active memberships. Refusals: `ASSIGNEE_UNRESOLVED`,
   `ASSIGNEE_ORG_MISMATCH`.
2. **Reviewer independence:** the assignee may not be the assigner
   (`REVIEW_SELF_ASSIGNMENT`) nor the revision preparer — revision
   creator, batch creator or named responsible person
   (`REVIEWER_IS_PREPARER`).
3. **One active review per revision:** an identical retry
   (same assignee + org) returns the existing review with
   `duplicate: true` (the lost-response contract); a different assignee
   while one is active refuses `REVIEW_ALREADY_ACTIVE`. After
   completion a fresh assignment (re-review) is allowed.
4. **Current revision only:** assigning to a superseded revision
   refuses `409 REVISION_SUPERSEDED` (mirroring seal). History stays
   comparable via `compare_revisions`.
5. **`due_at` is an instant:** when supplied it must be an
   offset-bearing ISO instant (`parse_instant`), normalised to UTC;
   past values are allowed (overdue is meaningful), garbage and
   date-only values refuse `VALIDATION_FAILED`.
6. **Only the assignee asks:** `add_question` requires
   `actor == review.assignee_person_id` (`NOT_REVIEW_ASSIGNEE`) — the
   named reviewer conducts the review (ADR 14 recipient-binding
   precedent). Completed reviews refuse new questions
   (`REVIEW_COMPLETED`); history is never reopened.
7. **Every question is preparer-actionable:** `field_ref`, `clause_ref`
   and at least one next owner (person and/or org) are required
   (`MISSING_BASIS`); a named next-owner person must resolve
   (`NEXT_OWNER_UNRESOLVED`), a named org must exist
   (`NEXT_OWNER_ORG_UNKNOWN`). Identical open-question retries return
   the existing item with `duplicate: true` + `duplicate_question_id`.
8. **Resolution identity binding:** the asker can never resolve their
   own question (`QUESTION_ASKER_CANNOT_RESOLVE`); when a next-owner
   person is named, only they resolve (`NOT_NEXT_OWNER`). Binding is
   checked after batch access but *before* `check_action`, so the
   invariant holds regardless of how broad a mandate is. Existing
   terminality (`QUESTION_ALREADY_RESOLVED`) and server-side
   actor/time recording are retained.

No schema change: assignee/asker/resolver identities and `due_at`
already exist as columns; this PR binds their meaning.

## Alternatives considered

- **Keep action-only authorisation (status quo).** Rejected: probe
  scenarios 6/10/11 show role+grant breadth is not identity. The PR-14
  acceptance is fundamentally about named people (assignee, next
  owner, resolver with actor and time).
- **Assignee = responder (the legacy test's semantics: reviewer assigns
  the preparer, then asks questions himself).** Rejected: it inverts
  the PRD flow — the reviewer conducts the review and compares versions
  after resubmission, while the preparer *responds* via the per-item
  next owner (which is exactly what `next_owner_*` already models).
  The legacy `TestReview` is superseded accordingly (assigner becomes
  the EPC admin; assignee the utility reviewer), following the PR-05
  precedent for tests encoding superseded semantics.
- **Allow multiple concurrent reviews per revision.** Rejected: it
  splits accountability and merges two histories into the preparer's
  per-field view. Re-review after completion is the escape hatch.
- **Bind resolution to next-owner org membership when no person is
  named.** Partially rejected: org-only ownership falls back to
  action + batch access + not-the-asker. A named person is the precise
  instrument; org-only is a deliberate, documented relaxation for
  team-owned items.
- **Permit questions on completed reviews (reopen).** Rejected: a
  completed review is a preserved record (same terminality class as
  PR-13 receipts); new objections belong to a new assignment.

## Consequences and failure modes

- The legacy review test is rewritten to the corrected flow; no other
  suite impact (no HTTP review tests existed; health markers bump to
  `pr-14`).
- A reviewer who is unavailable mid-review cannot delegate informally:
  the review must complete (all items resolved) before reassignment.
  Accepted — delegation evidence is a signing concern (PR-15), and
  silent hand-off would break the asker/resolver trail.
- `changes_requested` remains an unused status value in the schema
  (reserved); `in_review` on first question is retained.
- Preparer view and version comparison need no changes: items already
  carry reason/clause/next-owner with derived `next_action`, and
  `compare_revisions` serves the reviewer's after-resubmission
  comparison; tests now pin both behaviours.
