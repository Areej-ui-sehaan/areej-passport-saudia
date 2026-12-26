# ADR 12 — Declaration completeness assertion and server-derived restricted access (PR-07)

**Status:** implemented in PR-7 (audit of the PR-2 declaration slice).

## Context — system map before changes

```
preparer ─▶ cases.add_declaration ─▶ *batch_declarations* (per revision)
                    │                        │
                    │                        ▼
                    │              cases.declaration_completeness
                    │                (unknown blocker; restricted blocker
                    │                 iff reviewer_can_access_restricted=False)
                    │                        │
        ┌───────────┴──────────┐             ▼
        ▼                      ▼      policies.DECLARATIONS_COMPLETE
   submissions manifest   signing snapshot   ▲
   (entries verbatim)     (counts)           │
                              HTTP /checks + /declaration-completeness
                              ⚠ took reviewer_can_access_restricted from
                                the CLIENT (query/body) - self-attestation
```

Audit findings against PRD §04 PR-07 + field contract (probe-verified):

1. **Empty list passes silently.** A revision with zero declarations
   reported `complete=true`. Contract: "An empty list needs an explicit
   declaration of none, if permitted." No assertion concept existed.
2. **Restricted access was client-asserted.** Both HTTP entry points read
   `reviewer_can_access_restricted` from query/body, so any caller could
   flip a restricted disclosure to "satisfied" — the exact outcome PR-07
   forbids ("cannot satisfy a required check when the authorised reviewer
   lacks access"). Access must be derived server-side from the actor.
3. **Status incoherence stored, then passes.** `status=restricted` with no
   `restricted_ref` satisfies completeness (no ref ⇒ no blocker);
   `status=disclosed` with no completeness assertion likewise. A
   `declared` entry carrying a `restricted_ref` keeps the wrong label.
4. **Exact duplicate entries accepted**, including case/whitespace variants
   (`A1` / ` a1 `), double-counting the same additive on one revision.
5. Free-text fields stored unstripped; a garbage `unit` with no amount was
   stored verbatim. Amount grammar itself (kg/negative/rate refused,
   bare-number + unit normalised) was sound and is unchanged.

Blast radius: tightening (1) changes sealing behaviour for every packet
that implicitly relied on empty⇒complete — three test fixtures and the
seeded demo batch model complete packets and must now say so explicitly
(`none` assertion, or a real entry). The seeded policy already contains a
mandatory `DECLARATIONS_COMPLETE` SUBMISSION rule, so seal-time behaviour
is where the change lands.

## Considered alternatives

1. *Require at least one entry; drop the `none` concept.* Rejected: many
   batches legitimately declare no additives; the contract explicitly
   provides the declaration-of-none path.
2. *Sentinel declaration row for "none".* Rejected: pollutes the entry
   list, counts and manifest inventory with a non-additive row.
3. *Keep a caller-supplied access flag but honour it only from reviewer
   organisations.* Rejected: the flag is still self-attestation; the
   grant/role machinery already answers "may this actor do X on this
   project" at commit time (PR-02). Reuse it.
4. *Refuse sealing whenever a restricted entry exists and the sealer lacks
   access.* Rejected: the sealer is the preparer; restricted disclosures
   exist to be sealed *to* an authorised reviewer. The required check
   that must fail without access is the reviewer's evaluation. Seal-time
   (contractor checklist) therefore treats a properly referenced restricted
   entry as recorded — satisfied with an explicit rationale — while
   utility/both checklist evaluation derives access from the actor and
   fails closed. The stored check run records checklist + actor, so the
   distinction is auditable, not hidden.
5. *Model the assertion as a column on `batch_revisions`.* Rejected: a
   one-to-one table (`batch_declaration_assertions`) keeps the assertion's
   own actor/time/basis without widening a sealed-immutable table, and
   follows the `schema_pr05.py` additive-table pattern.

## Decision

- **Assertion:** `cases.set_declaration_assertion(assertion ∈ {none,
  complete})` on an unsealed revision (action `declaration_record`),
  journalled; re-assertion replaces the row. Completeness blockers:
  `MISSING_DECLARATION_ASSERTION` (no entries, assertion ≠ `none`),
  `DECLARATION_ASSERTION_CONTRADICTED` (entries exist, assertion = `none`),
  plus legacy-row guards `RESTRICTED_DISCLOSURE_UNREFERENCED` /
  `DISCLOSURE_ASSERTION_MISSING` for rows written before capture coherence.
- **Capture coherence in `add_declaration`:** `restricted` requires
  `restricted_ref`; `disclosed` requires a completeness assertion;
  a `restricted_ref` with a non-restricted explicit status is refused
  (`DECLARATION_STATUS_CONFLICT`); duplicate (name, product, supplier)
  case-insensitively on one revision is refused (`DUPLICATE_DECLARATION`);
  text fields stripped; `unit` must be a recognised volume unit.
- **Server-derived restricted access:** new action
  `restricted_disclosure_access` for `utility_reviewer`,
  `utility_decision_officer`, `records_officer` (role maps + seed grants).
  `cases.actor_can_access_restricted(store, actor, revision_id)` derives
  it via the existing commit-time `check_action`; HTTP completeness and
  checks endpoints ignore any client-supplied flag. `policies.run_checks`
  keeps its internal parameter, now fed only server-side.
- **Seal path:** contractor-checklist `DECLARATIONS_COMPLETE` evaluation
  treats restricted-only blockers as recorded (satisfied, rationale says
  reviewer access is still required at review); utility/both evaluation
  fails closed without derived access. Unknown/assertion blockers fail
  at every checklist.
- **Digest honesty:** the assertion joins `policies._input_snapshot`, so
  check-run digests change when the assertion changes.
- **Fixtures/seed:** sealing fixtures record an explicit `none`; the
  seeded B-047 batch gains the disclosed supplier-document entry the PRD
  §20 narrative describes, so the demo packet is declaration-complete.

## Consequences and second-order effects

- Packets that previously sealed on an empty declaration list now block
  with `MISSING_DECLARATION_ASSERTION` until the preparer asserts `none`
  or records entries — a balancing loop moved upstream, visible in the
  named blocker rather than silent.
- Reviewer-side reliance is unchanged for authorised reviewers (seeded
  grants updated); unauthorised callers can no longer flip the flag, in
  either HTTP endpoint. Direct service callers (`policies.run_checks`)
  remain trusted in-process code, as before.
- A restricted revision can seal (contractor view) but a utility-side
  check by an actor without the grant still reports `unknown` — the
  acceptance sentence holds where it is aimed.
- Legacy rows with incoherent status now surface as completeness blockers
  instead of passing; they cannot be created anew. History is not rewritten.
