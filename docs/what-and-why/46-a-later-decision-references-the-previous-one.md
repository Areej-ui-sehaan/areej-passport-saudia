# 46 — A later decision references the previous one

**Decision.** `decisions.supersedes_decision_id` records that a decision replaces
an earlier one. The previous decision must exist, be verified, sit on the same
batch and have no successor of its own; the new decision carries its own issuer,
reference and verification rather than inheriting them. A superseded decision
stops carrying the case, and the chain stays visible in
`status.decisions.superseded`.

## Why

PRD §14: *a later decision references the previous one and carries its own
authority.* Without the link, the decisions table of a case is a set: two
verified authorisations both "apply", and nothing distinguishes a re-issued
authorisation from a second independent one. That is exactly the ambiguity a
reviewer has to resolve by hand when an authority changes its mind — and the
withdrawal record (ADR 45) only covered the *negative* change, not the
replacement.

Carrying its own authority matters as much as the link. It would be convenient to
copy the issuer and external reference from the decision being replaced; it would
also let a recorder attribute a new authority to an old letter. The successor
therefore names its own issuer, its own reference, and is verified on its own
terms.

## What was chosen

* **A nullable column, not a new table.** Supersession is a relation between two
  rows of the same kind; a table of edges would add a join and a second place for
  the relation to go wrong. The column is additive and migrates existing
  databases (ADR 11 pattern).
* **Validation at record time.** Unknown previous (`SUPERSEDES_UNKNOWN`),
  unverified previous (`SUPERSEDES_NOT_VERIFIED`, `409`), different batch
  (`SUPERSEDES_OTHER_BATCH`), or an existing successor (`ALREADY_SUPERSEDED`,
  `409`, naming the successor so the caller can name the latest link).
* **Same batch, any revision.** The realistic sequence replaces the decision on
  an earlier revision with one on a newer revision; requiring the same revision
  would make the feature unusable for the case it exists for.
* **Status reads the chain.** Superseded decisions are removed from the
  verified set before authorisations and refusals are classified, so a superseded
  refusal no longer blocks and a superseded authorisation no longer carries. The
  chain is reported, not implied.
* **The event payload records the link.** `DECISION_RECORDED` carries
  `supersedes_decision_id`, so the signed history itself shows the chain even if
  the row is read in isolation.

## Consequences

* Status can now legitimately go from authorised to unauthorised **without** a
  withdrawal — a replacement decision that is a receipt or a refusal is a new
  basis, not a withdrawal of the old one.
* A chain of three (authorise → supersede with refusal → supersede with
  authorisation) is three rows, two links, and one live decision.
* Nothing is deleted: the superseded decision remains readable, and
  `status.decisions.superseded` maps each replaced decision to its successor.
* The same pattern is now available for any future "later record references an
  earlier one" (corrections, replacements of assessments, re-issues of notices)
  without inventing a new mechanism each time.
