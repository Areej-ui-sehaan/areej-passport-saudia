# ADR 17 — Check evaluation precedence, inapplicable rationale, exception hygiene (PR-12 audit)

**Context.** PR-12 (PRD §06) requires running independent contractor and
utility checklists returning `satisfied` / `failed` / `unknown` /
`inapplicable` **per rule**, each with source, actual input, rationale and
resolver; authorised exceptions recorded explicitly; an unknown mandatory
input, expired evidence or incompatible basis blocking its named stage;
and inapplicable rules carrying a reason plus scoped policy basis. The
§06 evaluation-precedence paragraph adds: *a current verified prohibition
or suspension first, then scope and mandatory information, then
deterministic requirements, then advisory items — keeping all reasons
even when one is sufficient to stop the evaluation; a reviewer cannot
override a binding prohibition with a note.*

ADR 05 built the slice (PR-3): deterministic evaluator kinds, stage +
checklist filtering, exception rows that may satisfy a mandatory rule but
never a prohibition. A PR-12 probe verified these defects:

1. **No precedence.** Results were ordered by `rule_code`, so an advisory
   rule (`AAA_ADV`) headed the list ahead of a failing prohibition, and
   blockers listed mandatory before prohibition alphabetically. The
   precedence paragraph was unimplemented.
2. **Misleading inapplicable rationale.** An inapplicable rule reported
   the rule's *reason text* ("ROUTE_X is required.") as its rationale —
   reading as an applicable requirement. The scoped basis rode along in a
   separate field but the headline said the opposite of the outcome.
3. **Exception hygiene.** Exceptions could be recorded already-expired
   (silently inert), without any `basis_ref`, and against rule codes that
   exist in no policy (typos recorded as if authorised).
4. **Legacy param crash.** A stored policy whose `min_litres` param was
   corrupt (written before PR-11's typed validation) crashed `run_checks`
   with `ValueError` — a 500 instead of a blocked stage.
5. **Vacuous pass.** A policy with *no* rules for the requested
   stage/checklist returned `status="pass"` with zero results — an
   unfamiliar condition turned into a passing default (PRD §04 forbids
   exactly this), distinct from the handled no-policy case.

**Considered alternatives.**

1. *Short-circuit evaluation at the first blocker (true precedence
   execution).* Rejected: the PRD also requires keeping *all* reasons even
   when one suffices to stop. Precedence is therefore presentation and
   blocker ordering over a complete evaluation, not early exit.
2. *Expire-aware mandatory evidence (`as_of=now` in scope verification).*
   Rejected: §05 states "Do not invalidate relevant earlier work solely
   because a certificate subsequently expired." Certificate validity is
   judged at report issue (ADR 03); a certificate already expired *at
   issue* fails scope today, and scan/review gates (PR-10) stop unusable
   files. Changing `as_of` would retroactively fail sound historical
   packets.
3. *Validate exception rule codes against the revision's eventual policy.*
   Rejected as unknowable at record time (policies resolve by key/event
   class at run time): existence in *some* policy version is the typo
   guard that fits the data available.
4. *Treat scoped-rule-with-unknown-scope as inapplicable.* Rejected: when
   the event class/route itself is unknown, inapplicability cannot be
   established; evaluating the rule is the fail-safe direction (it can
   only block, never silently pass a scoped requirement away). The
   inapplicable outcome requires a *known* mismatch plus basis.

**Decision.**

- **Precedence-ordered results.** After evaluating every matched rule
  (no short-circuit), results are ordered: prohibition severity first,
  then mandatory, then advisory; within mandatory, `unknown` (missing
  mandatory information) before `failed` (deterministic requirements),
  then `inapplicable`, then `satisfied`; within prohibition, `failed`
  before `unknown`. Blockers inherit this order. Suspension precedence
  is realised at the seal/decision layers (holds block there — PR-17
  slice), which `run_checks` does not consult. `EVALUATOR_VERSION`
  bumps to `checks-v2`.
- **Inapplicable rationale states the basis.** The result rationale
  becomes `Not applicable: <applicability_basis>` (basis field retained),
  instead of echoing the rule's reason text.
- **Exception hygiene.** `record_exception` requires `basis_ref`; an
  `expires_at` in the past is refused (`EXCEPTION_ALREADY_EXPIRED`); the
  `rule_code` must exist in some policy version (`EXCEPTION_RULE_UNKNOWN`).
  Prohibition non-exceptability is unchanged.
- **Evaluator robustness.** A non-numeric `min_litres` in a legacy stored
  policy yields `unknown` with an incompatible-basis rationale (blocking
  the named stage) instead of raising.
- **Fail closed on empty rule sets.** If a resolved policy has no rules
  for the requested stage/checklist, the run is `blocked` with a
  `NO_APPLICABLE_RULES` unknown result carrying the PRD missing-policy
  wording — never a vacuous pass.

**Consequences / second-order impacts.**

- Reviewers see the binding stop first: a failing prohibition heads both
  `results` and `blockers`, matching the precedence a human reviewer is
  told to apply; downstream consumers (`status.py` latest-run reading,
  seal gating) key off `status`/rule codes and are unaffected.
- Exception records now always carry an authorising basis and a live
  window (or none), so an `excepted: true` result is traceable to a real
  authorisation instead of a dead or basis-less row.
- Policies activated with rules only for other stages can no longer
  green-light a submission stage they do not cover; the failure shows up
  as the familiar missing-policy wording with a distinct code for triage.
- Certificate-expiry semantics are unchanged (validity at issue time);
  "expired evidence blocks" is realised by expired-at-issue scope failure
  plus the PR-10 scan/review gates on unusable files.

**Failure modes.** All new refusals are 422s with stable codes at record
time. Ordering changes are presentation-only over the same evaluated
results; input digests are untouched.
