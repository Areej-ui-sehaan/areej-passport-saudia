# PRD §01 conformance — what the audit found, and what changed

§01 reads: *a signed passport is the versioned record of a batch's journey — the
origin, the treatment, the custody, the quantity, the authority's response and
its eventual disposition. It can document a refusal, a withdrawal or an
unresolved disagreement just as clearly as an authorisation.*

This page is the result of testing that paragraph against the code, claim by
claim, rather than reading it back to itself. Three of its claims were not true;
all three are now implemented, and each has tests and an ADR.

## The audit

| §01 claim | Evidence before | Verdict |
| --- | --- | --- |
| The record is **versioned** | `batch_revisions`, sealed revisions, `signing.seal_revision`, snapshots marked superseded | **Done** — no change |
| It documents a **refusal** | `intent ∈ {REFUSAL, DIVERSION}`, latency-bounded refusals, `EXTERNAL_REFUSAL_OR_DIVERSION` | **Done** — no change |
| It documents a **withdrawal** | No intent, no link, no record; a withdrawn authorisation still counted | **Gap A — now closed**: `decision_withdrawals` (ADR 45) |
| It documents an **unresolved disagreement** | PR-23 disputes: `open`, `escalated`, `unresolved`, with reasons | **Done** — no change |
| A later decision **references the previous one** (§14) | No `supersedes_decision_id`; two verified authorisations could both claim to carry | **Gap B — now closed**: the supersession link (ADR 46) |
| The **recorder is not the issuer** | `RECORDER_CANNOT_BE_ISSUER`, `VERIFIER_MUST_DIFFER`, issuer resolution | **Done** — no change |
| The reader's **links are valid** | Every citation in the release table resolves to a module or a page that exists | **Valid** — no change |
| The **release table** ("P0 = PR-01…PR-40") | PR-39 and PR-40 had no module at all | **Gap C — now closed**: PR-39 and PR-40 implemented (ADRs 43, 44) |
| Indian legal terms used consistently | "authorisation", "consent", "diversion", "disposal" as the PRD uses them | **Done** — no change |

## Gap A — a withdrawal could not be recorded

The status computation counted every verified authorisation, so an authority that
withdrew its consent still left the case looking authorised. Nothing in the
schema could record the withdrawal, and the API had no route for it.

`decision_withdrawals` is its own signed record (ADR 45): it names the decision,
carries the issuer that issued that decision, may only target a verified
authorisation, is verified by an officer who is not the recorder, and is the only
thing that un-seats the authorisation — which then reports
`EXTERNAL_AUTHORISATION_WITHDRAWN` and keeps both records readable.

## Gap B — a later decision did not reference the previous one

`decisions` had no column pointing at an earlier decision, so the "versioned
record" of an authority's response was a set rather than a chain: a re-issued
authorisation was indistinguishable from a second, independent one, and nothing
recorded that the first had been replaced.

`decisions.supersedes_decision_id` (ADR 46) makes the link explicit:

* the previous decision must exist (`SUPERSEDES_UNKNOWN`);
* must be verified (`SUPERSEDES_NOT_VERIFIED`) — an unverified decision is not
  relied on, so nothing needs replacing;
* must belong to the same batch (`SUPERSEDES_OTHER_BATCH`), though not
  necessarily the same revision — a newer revision routinely supersedes the
  decision on the old one;
* may be superseded once (`ALREADY_SUPERSEDED`), so no two rows claim to replace
  the same act;
* the successor **carries its own authority**: the issuer, external reference and
  verification are its own, never inherited from the decision it replaces.

A superseded decision stops carrying the case (`status.decisions.superseded`
names the chain, `applicable_authorisations` excludes it) while both records stay
in the history. `supersedes_decision_id` is accepted on `POST /v1/decisions`.

## Gap C — the release table named rows that did not exist

The PRD's P0 boundary is "PR-01 through PR-40". PR-33 to PR-38 are covered by
existing modules under other row names (native signed evidence, the section 63
inventory, disclosure, exit); PR-39 and PR-40 were not built at all. Both are now
implemented ([PR-39](pr-39.md), [PR-40](pr-40.md)).

## What is still not claimed

* PRD §14's chain is implemented for decisions and withdrawals. A **correction**
  of a *sealed revision* still goes through a new revision, not a reference —
  that is a different mechanism and is out of §01's scope here.
* The audit checks the record's structure and the links between records. It does
  not audit the legal sufficiency of a particular authority's letter, which stays
  with the competent authority.

Full suite: **908 tests**; accessibility: **196/196 across 7 pages**.
