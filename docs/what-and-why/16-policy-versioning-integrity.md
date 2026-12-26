# ADR 16 — Policy versioning integrity: required fields, typed params, retained inputs, future-effective activation (PR-11 audit)

**Context.** PR-11 (PRD §06) requires every rule versioned with *policy
owner, jurisdiction, instrument and clause, event class, required evidence,
severity, effective interval, units or time basis, reason text and test
cases*, with **independent approval** for activation. Acceptance: *activate
a new policy during review; retain the earlier result and its inputs;
require a new evaluation before the current version can be relied on.*

ADR 05 built the slice (PR-3): `policy_versions`/`policy_rules` lifecycle
`draft → pending_approval → active → superseded`, approver ≠ creator, and
immutable `check_runs` bound to a policy version + input digest. A PR-11
probe verified these defects against the PRD text:

1. **Versioning fields optional.** `jurisdiction`/`instrument_ref` defaulted
   to `""`, and rules could omit `clause_ref`, `required_evidence` and
   `resolver` — a version could be activated carrying none of the fields
   that make it auditable.
2. **Malformed rule shapes crashed with 500s.** A string rule entry, a
   string test-case entry, or list `params` raised `AttributeError` past
   the validation boundary.
3. **Evaluator params untyped.** `min_litres="abc"` was stored happily and
   then crashed `run_checks` with `ValueError` at evaluation time — a
   stored policy that cannot be evaluated.
4. **Case-variant rule codes.** `qty` and `QTY` coexisted as distinct rules
   in one version, defeating duplicate detection and exception matching.
5. **Future-effective activation gap.** Approving v2 with
   `effective_from` next year immediately superseded the active v1, while
   `active_policy()` correctly skipped the not-yet-effective v2 — leaving
   *no* active policy in between (`active_policy()` → `None`, missing-policy
   blocks everywhere).
6. **Earlier inputs not retained.** `check_runs` stored only the input
   *digest*; the snapshot the digest was computed from was discarded, so
   the acceptance phrase "retain the earlier result **and its inputs**"
   was only half true. Stored runs also exposed no `policy_current` flag
   (only the fresh-run response did).
7. **MFA claim unenforced for policy approval.** ADR 05 states the approver
   must hold MFA, and `policy_approve` is a sensitive action — but
   `auth._require_mfa` only fires for sensitive *roles*, and
   `utility_reviewer` is not one, so an MFA-less reviewer approved fine.

**Considered alternatives.**

1. *Require every listed field including `event_class` and `units_basis`.*
   Rejected part-way: an empty `event_class` is the established wildcard
   ("all event classes", already how `active_policy` resolves), and the
   PRD says "units **or** time basis" — `time_basis` always stores a value
   (default `Asia/Kolkata`). What is required is what a version cannot be
   audited without: jurisdiction, instrument, per-rule clause, required
   evidence and resolver.
2. *Validate evaluator params lazily at evaluation (status quo).* Rejected:
   a policy that crashes evaluation is discovered at the worst moment
   (mid-review, possibly at submission sealing). Typed checks at version
   creation move the failure to the author, with the policy still draft.
3. *Delay `active` status until `effective_from` arrives (timer).* Rejected:
   no scheduler exists in this single-node pilot; `active_policy` already
   resolves by effective bounds, so status can be `active` with a future
   interval and resolution stays correct at every instant. The prior
   version simply remains active (bounded by the new `effective_from`)
   until the new one takes effect.
4. *Derive retained inputs by re-snapshotting at read time.* Rejected:
   inputs drift (quantities and evidence change per revision); the run's
   inputs must be the ones actually evaluated, frozen at run time.
5. *Fix MFA globally in `auth._require_mfa`.* The role-gated `_require_mfa`
   makes every sensitive *action* MFA-optional for non-sensitive roles
   (signing included) — a real auth-slice issue, but a global change now
   risks PR-15 signing semantics outside PR-11's scope. For PR-11 the
   approval gate itself is hardened (explicit MFA check in
   `approve_policy`, matching ADR 05's claim), and the global shape is
   recorded here as a known limitation for the signing/auth audit.

**Decision.**

- **Required versioning fields.** `create_policy_version` requires
  `jurisdiction` and `instrument_ref` (`missing_basis`). `_validate_rule`
  requires `clause_ref`, `required_evidence` and `resolver` per rule.
  `event_class=""` remains the all-classes wildcard; `time_basis` is
  always stored (default `Asia/Kolkata`), satisfying "units or time basis".
- **Rule shape validation.** `rules` must be a list of dicts; `test_cases`
  a list of dicts with `name` + recognised `expected_outcome`; `params` a
  JSON-serialisable dict. Shape violations are 422 `POLICY_RULE_INVALID`,
  never a 500. `rule_code` is normalised to upper case.
- **Typed evaluator params.** Per-kind checks at creation
  (`POLICY_PARAMS_INVALID`): `QUANTITY_PRESENT.min_litres` numeric ≥ 0
  (bools rejected); `EVIDENCE_MANDATORY.required_matrix` and
  `MANUAL_ATTESTATION.attestation_field` non-empty strings when present;
  `applies_event_class`/`applies_route` non-empty strings when present.
- **Future-effective activation.** `approve_policy` supersedes priors only
  when the new version is already effective (`effective_from` null or
  ≤ now). For a future `effective_from`, priors stay `active` with
  `effective_to` bounded to the new start; `active_policy`'s bound filter
  resolves the right version at any instant.
- **Retained inputs.** Additive `check_runs.input_snapshot_json`
  (`schema_pr11.py`, ADR 11 migration) stores the exact snapshot each run
  evaluated; `_public_run` exposes it as `inputs`. The input *digest*
  computation is unchanged. `get_run`/`list_runs` now also expose
  `policy_current`.
- **Currentness respects effective bounds.** `run_is_current` requires the
  run's policy version to be `active` **and** within its effective
  interval *now*; `run_checks`' own `policy_current` re-resolves with the
  call's `as_of` instead of silently using now.
- **Approval requires MFA.** `approve_policy` explicitly requires
  `actor.mfa_verified` (403 `MFA_REQUIRED`, mirroring `_require_mfa`)
  in addition to the existing independent-approver rule. Owner-org
  spoofing was already refused (`OUT_OF_SCOPE`) and is unchanged.

**Consequences / second-order impacts.**

- The seed policy and all test helpers gain `required_evidence`; no
  behavioural assertions change. Policy authors must now say *why* a rule
  exists (clause), *what proves it* (required evidence) and *who resolves
  it* (resolver) before activation — the audit trail the PRD asks for.
- A future-dated policy can be approved during review without creating a
  coverage gap: the incumbent keeps governing until the new interval
  starts, and runs taken under it stay current exactly as long as they
  should. The PR-11 acceptance sequence (activate mid-review → earlier
  run retained with inputs, non-current → re-evaluate) is unchanged for
  immediate activations.
- Stored runs grow by one snapshot each (pilot scale: fine); reviewers can
  now answer "what inputs produced this result?" for any historical run
  without trusting a digest alone.
- The global `_require_mfa` role-gating remains for other sensitive
  actions (signing, sealing) — flagged for the PR-15/auth audit rather
  than changed mid-PR-11.

**Failure modes.** Malformed policy payloads get stable 422 codes at draft
creation; evaluation can no longer crash on stored params for the typed
keys. Approvals that would strand a policy key without an active version
no longer exist by construction.
