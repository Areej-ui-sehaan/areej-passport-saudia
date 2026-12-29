# 62 — An abstention is the honest output, and the layer cannot move a status

PRD §26 asks for a planning advisory that is useful without ever being authority.
The hard parts are not the maths; they are the two places where every real system
that tried this quietly cheated. Both cheats are cheap, both look like robustness,
and both produce a number where there should have been a sentence.

**The cheat: fill the gap.** A model is asked for an estimate on a site it was never
calibrated on, or against a calibration eight days old, or with the evidence
snapshot missing. The natural engineering response is to fall back — widen the
interval, use the last good calibration, assume the evidence has not changed — because
the caller wants a number and something is better than nothing. §26 forbids exactly
this: *"Invalid scope, stale evidence, unsuitable calibration or model failure removes
the advisory."* So `abstain` is a first-class disposition, not a degraded advisory:
when a reason exists the interval is `None`, not widened, and the record carries the
named reason (`UNSUPPORTED_PROFILE`, `CALIBRATION_STALE`, `EVIDENCE_MISSING`,
`FIELD_VALIDATION_MISSING`, `MODEL_FAILURE`, `REFERENCE_UNAVAILABLE`) plus a sentence a
planner can act on. A number printed beside an abstention is read as a number —
that is how a withheld advisory becomes an estimate again.

**The cheat: zero uncertainty.** §27's conformal example gives the other trap. With
`n = 99` at level `0.9` the finite-sample rank is `ceil(100 × 0.9) = 90`, and the 90th
smallest residual sets the half-width. At level `0.99` the rank is `100 > 99`, and the
temptation is to clamp the rank to `n` — an interval that is finite, small, and a lie —
or to report a width of `0`. Both are refused: the rank is computed as stated and a
rank beyond `n` withholds the interval with `CALIBRATION_TOO_SMALL`, because the honest
statement is "this calibration cannot support that level", not "uncertainty is nil".

**The structural decision: the guarantee is the import list.** Every other refusal in
this repository is a check inside a function, and checks can be refactored away. The
layer's central promise — *"no resulting command can change authority status"* — is
made true two ways. First, `app/planning_study.py` imports no module that writes a
status: no `authority`, no `submissions`, no `decisions`, no `signing`, and a test
parses its import list to keep it that way. Second, A12 is replayed as a *row count*:
every authority table (`authority_profiles`, `authority_profile_versions`,
`instruments`, `scope_findings`, `route_assessments`, `decisions`,
`decision_withdrawals`, `signed_artefacts`, `submissions`, `holds`) is counted before
and after a supported advisory, an abstention, a hold, a referral and a disagreement,
and the counts are identical. Teaching this component to write a status would need a
new import and a test failure, not a plausible-looking edit inside a handler.

**A hold outranks the advisory, and the advisory says so.** The one place a research
result meets an operational rule is a batch that already has a covering hold. The
disposition is `HOLD` with the reason `RULE_OR_HOLD_PRECEDENCE` — never
`ELIGIBLE_FOR_REVIEW` with the hold mentioned in prose, because prose is what a
downstream screen drops. §26's *"rules and verified holds always take precedence"* is
a field in the record, and the same field is what a human reviewer is shown.

**"Go" is a phrase with one meaning.** `ELIGIBLE_FOR_REVIEW` is the strongest thing
this module can say, and `can_issue_authorization` is `False` in every record it
writes — in the supported case as much as the abstaining one. The commercial
shorthand the PRD warns about ("go") is served by `next_task`
(`REQUEST_HUMAN_REVIEW`, `REQUEST_REVIEWER_ESTIMATE`, `FOLLOW_INSTRUCTION`), which is a
thing a person does next, not a permission. A reviewer's override is recorded as a
disagreement with both views kept, is never used for training, and a *confirmed* rule
violation disables the display until review — because the failure mode §27 describes
is not a wrong number, it is a number that was acted on.

**Both layers start disabled, and stay independent.** `research_layers` starts with
`LAYER2` and `LAYER3` at `DISABLED`, so the honest state of a fresh install is "no
research advice", and every advisory call is refused with `LAYER_DISABLED` until a
dated packet is promoted. Disabling layer 2 leaves layer 3 untouched and vice versa —
the layers are separately installable, so they must be separately switchable, or the
"independent" claim in the PRD is a claim about configuration files rather than
behaviour.
