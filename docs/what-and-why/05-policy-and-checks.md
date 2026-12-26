# ADR 05 — Versioned policy, deterministic checks, exceptions (PR-11/PR-12)

**Context.** PR-11 requires every rule versioned with owner, jurisdiction,
instrument + clause, event class, required evidence, severity, effective
interval, units/time basis, reason text and test cases, with *independent*
approval for activation. Activating a policy mid-review must retain the
earlier result and its inputs, and require a new evaluation before the current
version can be relied on. PR-12 requires independent contractor and utility
checklists returning satisfied/failed/unknown/inapplicable per rule with
source, actual input, rationale and resolver, plus explicit authorised
exceptions.

**Alternatives considered.**
1. *Hard-code rules in the evaluator (PR-1 authority style).* Rejected for
   PR-11: the policy owner must be able to version rules without a release.
2. *Free-form rule expressions.* Rejected: an expression language is a
   security and audit risk; deterministic evaluator *kinds* over stored facts
   are testable at boundaries (equality, before/after, unknown, wrong units).
3. *Chosen:* `policy_versions` + `policy_rules` rows; a small set of evaluator
   kinds (`QUANTITY_PRESENT`, `PARTIES_READY`, `DECLARATIONS_COMPLETE`,
   `CUSTODY_COMPLETE`, `EVIDENCE_MANDATORY`, `ROUTE_ASSESSMENT`,
   `MANUAL_ATTESTATION`) reading authoritative stored facts only.

**Decision.**
- Lifecycle `draft → pending_approval → active → superseded`; the approver
  must be a different person than the creator (independent approval) and hold
  MFA. Activation supersedes the prior active version for the same policy key
  and records the effective interval; the superseded version stays readable.
- `check_runs` are immutable: policy version id, input digest, evaluator
  version, per-rule outcome/source/actual/rationale/resolver, exceptions used.
  A run is only *current* while its policy version is still the active one —
  activation therefore forces re-evaluation before reliance (PR-11 test).
- Stages: `SUBMISSION` gates sealing, `COVERAGE` gates any claim of external
  applicability, `CLOSEOUT` is reserved for later actuals. Prohibition-severity
  failures outrank everything and cannot be excepted; exceptions are explicit,
  authorised, time-boxed rows and never suppress the underlying result.
- Missing policy yields the PRD wording (“Review blocked. Confirm the
  applicable requirements with the authority.”) as an `unknown` blocker, never
  a pass. Inapplicable requires a reason + scoped basis on the rule itself.

**Consequences.** Evaluators read through `cases`/`custody`/`evidence`/
`authority` projections, so a policy run can never disagree with the packet it
gates. New evaluator kinds are added as code + tests; rule *content* (clauses,
evidence, severity) changes without a release, but stays independently approved.

> **PR-11 audit amendment (ADR 16).** The PR-11 slice is hardened: the
> versioning fields are required at draft creation (jurisdiction,
> instrument, per-rule clause/required-evidence/resolver), rule shapes and
> evaluator params are type-validated (no 500s at evaluation), rule codes
> are normalised, future-effective activations no longer strand a policy
> key without an active version, check runs retain their full input
> snapshot (not just its digest) and expose `policy_current`, currentness
> respects effective bounds, and approval explicitly requires MFA. See
> [`16-policy-versioning-integrity.md`](16-policy-versioning-integrity.md).
>
> **PR-12 audit amendment (ADR 17).** Check evaluation now applies the
> §06 precedence (prohibition first, then mandatory information, then
> deterministic, advisory last — all reasons kept), inapplicable results
> state their scoped basis as the rationale, exceptions require a basis
> reference, a live window and a real rule code, corrupt legacy params
> degrade to a blocking `unknown` instead of a crash, and a policy with no
> rules for the requested stage/checklist blocks instead of passing
> vacuously. See
> [`17-check-evaluation-precedence-and-exceptions.md`](17-check-evaluation-precedence-and-exceptions.md).
