# Batch Passport India

A software and data product concept for documenting, reviewing, and learning from one-off industrial water discharge events in India. The initial use case is commissioning and flushing water from data-centre cooling systems before any proposed discharge to a sewer or treatment facility.

## Documents

- [Product requirements document](BatchPassport-PRD.md) — product scope, actors, workflows, requirements, safety boundaries, and acceptance criteria.
- [Delivery plan](BatchPassport-Delivery-Plan.md) — phased build strategy, India pilot framing, operating model, risks, and validation plan.

## Current state

**Live figure.** This block is the only place in this file that states the present. Everything
under *Implementation* below is **history**: each of those sections quotes the suite size as it
stood when that PR merged, which is why they do not agree with each other and were never meant to.
The release marker and the suite size here are checked against the code by
[tests/test_pr68_readme.py](tests/test_pr68_readme.py), so a future PR that forgets to move this
block fails the build instead of leaving a stale paragraph behind.

| | |
| --- | --- |
| Release marker, as `/health` serves it | `pr-73` (constant `app.RELEASE`) |
| Full suite at the last merge | 2,803 tests, `OK` (1,355 s) |
| Runtime | Python 3.11 standard library only — SQLite + `http.server`, nothing to install |
| Data | the fictional `IN-MH-TTC-DEMO` fixture; no real site, person or company anywhere |
| Entry points | `python3 -m app` (UI + API), `python3 -m app.<module>` (per-slice CLIs in `docs/`) |

```bash
python3 -m unittest discover -s tests     # the full suite
BATCH_PASSPORT_DEV_MODE=1 python3 -m app  # demo UI + API on http://127.0.0.1:8000
```

### Delivery plan progress

| Plan section | PRs | Merged | What is in it |
| --- | --- | --- | --- |
| §01 — Fund the evidence layer first | 55–58 | yes | the pilot register, the release acceptance run, and the evidence-level vocabulary |
| §02 — What the Navi Mumbai records establish | 59–62 | yes | leads are citations not proof; four questions a consent answers; probe, parties and applicability |
| §03 — Size demand from commissioning records | 63–67 | yes | the case as unit, demand as intention, the first-call register, the smallest sale, the offer |
| §04 — Test the gap against real alternatives | 69–73 | **yes** | the alternative register, the fixture clock, the replay with the one-day test, the gap claim that points at it, and the buyer's briefing with no price and no recommendation on it |

Reading order for anyone new: this block, then [docs/pr-73.md](docs/pr-73.md) (the current slice:
the briefing a buyer is shown, eight fixed sections with no price and no recommendation) and
[pr-72](docs/pr-72.md) (the gap claim, which is a pointer at a replay and states what it leaves
open), then
[pr-71](docs/pr-71.md) (the replay on the same redacted case, and §04's one-day test), then
[pr-69](docs/pr-69.md) (an alternative is a citation with a demonstration to request), then
[pr-70](docs/pr-70.md) (the fixtures move with the clock), then
[pr-68](docs/pr-68.md) (the block you are reading, and the test that keeps it true), then the five
§03 slices — [pr-63](docs/pr-63.md) → [pr-64](docs/pr-64.md) → [pr-65](docs/pr-65.md) →
[pr-66](docs/pr-66.md) → [pr-67](docs/pr-67.md) — and then the ADRs they cite.

## Product thesis

Start with a shared, tamper-evident batch record and two-party review workflow. Treat every decision as attributable to named people, evidence, time, and site-specific authority. Add decision support only after utilities, contractors, domain experts, and regulators have validated the data model and the operating workflow. Any model output must remain an advisory input to the responsible utility and competent authorities.

## India focus

The documents frame an initial Maharashtra pilot and discuss Indian utility, industrial-estate, and regulatory contexts, including state pollution control boards, industrial development authorities, CETPs, municipal sewer operators, and applicable consent conditions. Site permissions and legal requirements vary; the documents are product planning material, not legal, engineering, or discharge authorization.

## Status

Planning drafts for discovery and pilot design, plus the first engineering slice (PR 1, below). They do not establish that any site may discharge, replace laboratory analysis, or grant regulatory approval. Verify current law, permits, local bylaws, and utility requirements with qualified Indian counsel and the relevant authority before implementation.

## Implementation — PR 1: Identity & authority

[docs/pr-1.md](docs/pr-1.md) describes the first build iteration: organisations, invitations, MFA-gated sensitive roles, scoped grants with commit-time rechecks, project party maps, immutable site/authority profiles, and the instrument-scope / route-obligation evaluator (PR-01–PR-04, PR-33, PR-34; acceptance A01/A14/A15). It runs on the Python 3.11 standard library only (SQLite + `http.server`, no dependencies to install):

```bash
python3 -m unittest discover -s tests -v          # 322 automated tests (31 PR-1 + 39 PR-2 + 24 PR-3 + 28 PR-4 + 20 PR-5 + 19 PR-6 + 14 PR-7 + 14 PR-8 + 22 PR-9 + 21 PR-10 + 13 PR-11 + 13 PR-12 + 16 PR-13 + 17 PR-14 + 15 PR-15 + 16 PR-16)
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

All seeded data is the fictional `IN-MH-TTC-DEMO` Maharashtra fixture. Later iterations (signing, stops, exports) are sequenced in the delivery plan §12 and are not part of PR 1.

## Implementation — PR 2: Cases, custody, evidence & transport

[docs/pr-2.md](docs/pr-2.md) describes the second iteration (Delivery Plan §12 Iteration 4): batch/revision identity with verified-context asset binding, quantity capture with Indian unit/IST normalisation (A16), declarations, reserve-once lineage splits, sample custody handoffs, immutable lab evidence with independent scope verification (PR-37/A18), and transport reconciliation to a 0.7 kL site balance (PR-36/A17). ADRs live in [docs/what-and-why/](docs/what-and-why/). Same stdlib-only stack:

```bash
python3 -m unittest discover -s tests -v          # 70 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 3: Immutable inputs

[docs/pr-3.md](docs/pr-3.md) describes the third iteration (Delivery Plan §12 Iteration 5): versioned policies with independent approval and immutable check runs (PR-11/12), submission packet/sealing/dispatch/receipt tracking (PR-13), review questions (PR-14), single-use signing challenges with stale-tab rejection (PR-15), typed decisions (PR-16), and native-signed-evidence distinctions with a section-63 support inventory (PR-38/A19). ADRs 05–07 live in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 122 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 4: Signed decision (status, holds, actuals, disputes)

[docs/pr-4.md](docs/pr-4.md) describes the fourth iteration (Delivery Plan §12 Iteration 6, "signed decision"): computed current status with the §08 precedence table and creation-time snapshots (PR-17), immediate protective holds with a hold-first signing race guard and documented releases (PR-18), escalation notices where e-mail delivery is never acknowledgement (PR-19), execution actuals accepted even after expiry (PR-20), immutable closeout reconciliation balancing the B-047 identity 12,000 = 4,500 + 6,800 + 700 against an authorised tolerance (PR-21), follow-up outcomes where a missing report stays "Unknown" (PR-22), and disputes that reopen closed records without rewriting signed facts (PR-23). ADRs 08–09 live in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 122 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 5: Case identity audit (PR-05)

[docs/pr-5.md](docs/pr-5.md) describes the PR-05 audit pass over the PR-2 case slice: facility-scoped asset identity where a tank name reused on another site binds inside its verified context, scan/typed-ID resolution that blocks ambiguous matches instead of guessing a facility, responsible-person resolution against verified membership, reasoned revisions and related batches for material changes with observable prior lineage, and duplicate-detection warnings with a logged distinctness basis (never an automatic merge). ADR 10 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 142 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 6: Quantity capture audit (PR-06)

[docs/pr-6.md](docs/pr-6.md) describes the PR-06 audit pass over the PR-2 quantity slice: per-unit rate factors (MLD is a megalitre/day, not a kilolitre/day — the old derivation was wrong by 1000×), exact Decimal rate derivation, canonical Indian grouping, submitted-unit retention, coherent missing/zero/estimated/measured states, complete ordered proposed windows with originals retained, validated precision and time zone, and a recorded instrument rate basis required before any rate becomes a volume. ADR 11 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 161 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 7: Declaration audit (PR-07)

[docs/pr-7.md](docs/pr-7.md) describes the PR-07 audit pass over the PR-2 declaration slice: an explicit completeness assertion so an empty declaration list cannot pass silently, capture-time status coherence (restricted⇔reference, disclosed⇔assertion) and duplicate refusal, and restricted-disclosure access derived server-side from actor grants — the HTTP endpoints no longer honour a client-supplied access flag. ADR 12 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 175 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 8: Lineage audit (PR-08)

[docs/pr-8.md](docs/pr-8.md) describes the PR-08 audit pass over the PR-2 lineage slice: split coherence (allocation equals recorded child opening, no self-splits, one split-parent per child, no lineage cycles, no closed-batch splits — all checked inside the write transaction), explicit reasoned merge links that close the merged batch without rewriting history, and revision comparison that flags physical changes hiding under an administrative kind. ADR 13 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 258 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 9: Custody audit (PR-09)

[docs/pr-9.md](docs/pr-9.md) describes the PR-09 audit pass over the PR-2 custody slice: acceptance binds to the offer's named recipient with server-derived sender/recorder identities (no self-acceptance, no sender-org spoofing), receipts are terminal with reasoned denials that dispute the sample, completeness follows the latest handoff in insertion order, receipt references are unique registry-wide, sealed revisions refuse custody mutations, and the missing PR-09 fields land (`storage_ref`, custodian transfer, post-receipt final disposition). ADR 14 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 211 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 10: Evidence audit (PR-10)

[docs/pr-10.md](docs/pr-10.md) describes the PR-10 audit pass over the PR-2 evidence slice: imports always land quarantined/pending (no self-clearing), the computed byte digest is authoritative, correction chains are same-report and single-superseder, scan transitions are monotonic, a human review acceptance gates rule use alongside scan clearance and the in-scope official reference, superseded versions satisfy nothing, and a superseding correction flags decisions taken on the old version — downgrading their reliance until an independent two-step re-verification. ADR 15 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 232 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 11: Policy audit (PR-11)

[docs/pr-11.md](docs/pr-11.md) describes the PR-11 audit pass over the PR-3 policy slice: the PRD versioning fields are required at draft creation, rule shapes and evaluator params are type-validated (no more 500s at evaluation), rule codes are normalised, future-effective activations keep the incumbent active until the new interval starts (no policy-less gap), check runs retain their full input snapshot alongside the digest with bound-respecting `policy_current`, and approval requires MFA plus an independent approver. ADR 16 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 245 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 12: Checks audit (PR-12)

[docs/pr-12.md](docs/pr-12.md) describes the PR-12 audit pass over the PR-3 checks slice: results and blockers now follow the §06 evaluation precedence (prohibition first, then mandatory information, deterministic requirements, advisory last — with all reasons kept), inapplicable results state their scoped policy basis as the rationale, authorised exceptions require a basis reference, a live window and a real rule code (and still can never satisfy a prohibition), corrupt legacy evaluator params degrade to a blocking `unknown` instead of crashing, and a policy covering neither the stage nor the checklist fails closed instead of passing vacuously. ADR 17 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 258 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 13: Submission audit (PR-13)

[docs/pr-13.md](docs/pr-13.md) describes the PR-13 audit pass over the PR-3 submission slice: a sealed revision's packet is the stored manifest and check run (never recomputed from live data, no fresh check run on preview), seal requires the exact destination and shaped declared omissions with identical-parameter retries idempotent and parameter-changing retries refused, the manifest binds the declaration assertion, dispatch/reviewer/official receipts are terminal facts with recorder identity, per-kind unique references, ordering (official receipt after dispatch, reviewer and official independent) and validated instant timestamps. ADR 18 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 274 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 14: Review audit (PR-14)

[docs/pr-14.md](docs/pr-14.md) describes the PR-14 audit pass over the PR-3 review slice: assignees must resolve to real people independent of the preparer (no self-review), one active review per revision with idempotent assignment retry, only the named assignee raises item-level questions, every question carries its single field, source clause and named next owner (missing evidence vs substantive objection preserved for the preparer view), completed reviews are terminal, and resolution is identity-bound — the asker can never resolve their own question and only the named next owner can. ADR 19 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 291 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 15: Signature audit (PR-15)

[docs/pr-15.md](docs/pr-15.md) describes the PR-15 audit pass over the PR-3 signing slice: challenges now bind sealed packets only (never live draft manifests with caller-supplied context), challenge TTLs are server-bounded so garbage refuses validation instead of crashing or minting absurd expiries, delegation evidence is always derived server-side, superseded revisions refuse new challenges while the second-tab race still fails completion with 412 REVISION_SUPERSEDED, and signature history is insertion-ordered. MFA, signer binding, single-use hashed tokens, expiry and explicit refusal were already enforced and are now pinned by tests. ADR 20 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 306 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 16: Decision audit (PR-16)

[docs/pr-16.md](docs/pr-16.md) describes the PR-16 audit pass over the PR-3 decision slice: reliance is now window-aware (expired authorisations block instead of relying, future windows withhold reliance until a verification after the window opens), issuers and packet linkage resolve at record time, conditions are shape-validated and their fulfilment is re-attested by the independent verifier (unmet prerequisites stay blocked even after both parties act), the issuer cannot verify their own issuance, duplicate external references per revision are idempotent, and receipts can never appear as authorisations. ADR 21 lives in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 322 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 24–28: Evidence access and disclosure (export, verify, retain, disclose, exit)

[docs/pr-24.md](docs/pr-24.md) … [docs/pr-28.md](docs/pr-28.md) describe the seventh iteration (Delivery Plan §12, PRD §10): a signed export package bounded by a committed sequence — reproducible content hashes despite different packaging dates, readable chronology, originals rather than references, and a redacted derivative that can never claim original completeness (PR-24); an offline verifier with independently supplied signer roots and distinct outcomes for a changed byte, a removed attachment and an omitted timestamp chain (PR-25); retention obligations resolved by record class and party where a cancellation during a hold leaves the records retrievable and no organisation can lift another's preservation hold (PR-26). The PR-26 amendment follows PRD §23 further: a schedule names the instrument that creates the duty and the trigger date, ICT logs keep the CERT-In 180-day minimum while research use stays restricted and off by default, a record class with no schedule is an exception in the classification queue and an unresolved obligation is held for review and escalated to an accountable officer with a review date, `AUTHORISED` now waits for a party owner's approval before execution rechecks holds immediately before disposition and writes a disposal certificate with its ledger digest and backup expiry, a contractor seeking deletion under another organisation's hold gets a logged and referred conflict with reads segregated to the hold owner, and a restore applies the disposition ledger so disposed classes come back withheld ([docs/pr-26.md](docs/pr-26.md), ADR 36); a restricted/shared/releasable field register with designated-reviewer disclosure decisions, an independent second check and omissions bounded by the approval (PR-27). The PR-27 amendment implements the procedure that row points at: every withheld category names its Right to Information exemption clause with a basis and a s.8(2) public-interest override that releases instead of withholding, the decision records whether the record could be severed under s.10 (`PARTIAL_RELEASE` / `FULL_RELEASE` / `WITHHELD_IN_FULL` with a reason), third parties served under s.11 have a ten-day representation window and a written waiver, an objection must be answered on the statute rather than by a confidentiality mark, and the original package keeps its digest and completeness claim while the derivative carries the frozen decision basis ([docs/pr-27.md](docs/pr-27.md), ADR 37); and an exit delivery that hands a copy and a verifier to both approved destinations, records acceptance, residual obligations and deactivation, and lets a utility custodian verify the retained package after the billed account closes (PR-28). The PR-28 amendment implements the rest of PRD §23's exit clauses: an exit plan recorded before the first live case names the successor and who bears transfer, cost and post-closure funding, and supersedes rather than rewrites its predecessor; a delivery cannot be made without it and cannot rename its successor; the delivered verifier is pinned to a supported release and its support window must outlive the project's longest binding retention obligation (a shorter window is refused, and every delivery states `VALID`/`LAPSED`); closure checks the custodian's copy is still the retained package and snapshots the protective holds then in force; and after closure only the designated custodian may verify, with the result stating its own independence and the plan's funding and retrieval references ([docs/pr-28.md](docs/pr-28.md), ADR 38). The PR-25 amendment completes PRD §16's handover clause: a checksum-pinned verifier release published as an offline kit with a specification, a signed example and deliberately failed fixtures, compatibility fixtures per archive format version, retirement that requires a tested migration against the preserved original, and trust resolved at the stated signing time rather than at verification time ([docs/pr-25.md](docs/pr-25.md), ADR 34). The second PR-25 amendment implements PRD §17's export contract — a request records cutoff, purpose and permitted audience and answers `202` with a job id, and entitlement is rechecked at assembly and again at download, so a lapse names the moment of the check instead of producing a smaller package — and PRD §16's *newest externally witnessed sequence*: the verifier reports the sequence a checkpoint actually witnesses (`newest_witnessed_seq`, `witnessed_horizon`), distinguishes an intact prefix with an unwitnessed tail (`UNWITNESSED_TAIL`) from an archive that stops before a witnessed sequence (`HISTORICAL_ONLY`), and never lets a valid prefix stand in for the whole history (A08). ADRs 29–41 live in [docs/what-and-why/](docs/what-and-why/).

```bash
python3 -m unittest discover -s tests -v          # 755 automated tests
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # demo UI + API on http://127.0.0.1:8000
```

## Implementation — PR 29: Availability and usability measurement (reliability)

[docs/pr-29.md](docs/pr-29.md) describes the eighth iteration (PRD §11): a
declared measurement window freezes the pilot profile before any load is
applied, so a rehearsal reports `pilot_profile: false` instead of inheriting the
label; every sample names its core operation, latency and outcome, and a read
also carries the committed sequence it was served at and the head it observed —
a read behind the head is counted as stale, excluded from successes and never
treated as a successful live read, whatever the client claims; the report
carries p50/p95/p99 per operation with sample sizes, errors, timeouts, stale
read count and availability against the 99.9% target, with external signing
refused as a core sample because PRD §11 excludes it; too few samples is
`INSUFFICIENT_DATA` rather than `PASS`; a safety-relevant defect makes the
verdict `BLOCKED` even at 100% availability; and the release gate accepts only a
pilot-profile pass or a lesser profile accepted on the record with its basis
([docs/pr-29.md](docs/pr-29.md), ADR 39). The live read (`GET
/v1/batches/{id}/live`) states its watermark and hides current authority once a
confirmation is 30 seconds old. `python3 -m app.loadtest` runs the 30-minute
mixed test at 50 sessions, 100,000 case revisions, 10% writes and file workers,
reporting the percentiles, errors and sample sizes.

## Implementation — PR 30: Recovery (independent receipts, isolated restore, reliance gate)

[docs/pr-30.md](docs/pr-30.md) describes PRD §11's recovery row: acknowledged
evidence and committed protective stops are receipted into a hash-chained
journal **outside** the database, so a restore can be compared with something
the database cannot fabricate; `python3 -m app.recovery drill` restores an
isolated copy with SQLite's online backup and reconciles it against that
journal, comparing the sequence heads (restored, receipted, gap, lost commits,
loss window), the object inventory both ways (missing, changed digest,
unreceipted) and the committed stops, and enforcing the four-hour recovery and
five-minute loss targets against the declared incident time; a receipted stop
missing from the copy blocks reconciliation outright and reopening is refused
with the missing stop named; and while a copy is unreconciled or unreopened
`auth.check_action` answers `423 RELIANCE_BLOCKED` for anything that would
create, decide, transfer, disclose or dispose, while reads, verification
exports and the recovery actions stay reachable ([docs/pr-30.md](docs/pr-30.md),
ADR 40).

## Implementation — PR 31: Access (WCAG 2.2 AA for the core paths)

[docs/pr-31.md](docs/pr-31.md) describes PRD §11's access row. The static demo
page is gone: the web surface is now five rendered pages — a return, a stop
report, an export request, a review-before-signing step and the conformance
report itself — served by `app/ui.py` and drawn only from the versioned API.
Each page carries a skip link, one `main`, ordered headings, labelled controls,
help text wired with `aria-describedby`, an alert region focus can move to and a
`role="status"` region every result is written into; states are a symbol, a word
and a border (`■ HELD`, `▲ REVIEW`, `● READY`), never a colour alone; focus is
drawn with a 3px `:focus-visible` outline that no rule removes, scrolls clear of
anything and meets the 24px target size; the layout reflows to one column at
200% zoom with no fixed-height or `nowrap` text, so no decision text is hidden;
and signing is preceded by a review panel that lists the revision, quantity,
declaration, sealed state, decision and conditions, with the sign control
`disabled` until the reviewer confirms. `app/accessibility.py` audits the markup
that actually ships — 140 structural checks across 21 WCAG 2.2 criteria, with
eleven text and eight non-text contrast pairs measured from their hex values,
and thirteen tests that inject a defect and require the matching rule to fail —
and publishes the result as `GET /v1/accessibility/audit`, as `/app/audit` and as
`python3 -m app.accessibility` (exit 3 on failure). Two criteria (keyboard trap,
consistent help) are named as manual rather than claimed, and the limits of a
structural audit are stated in the report itself ([docs/pr-31.md](docs/pr-31.md),
ADR 41).

## Implementation — PR 32: Operations (dependency health, staffed alarms and the reliance gate)

[docs/pr-32.md](docs/pr-32.md) describes PRD §11's operations row and PRD §24's
signals. Ten dependencies are now a registry, not a dashboard promise: each
check names the group that owns it, the group it escalates to, whether its
outage invalidates reliance, and the fallback instruction that applies.
`python3 -m app.operations status` evaluates all ten and prints the queue ages,
the witnessed-against-local sequence heads, the expired grants, the delivery
failures and the staffed roster; a check whose probe cannot answer is
`UNAVAILABLE` and a capability absent from the deployment is `DEGRADED`, so an
unreadable journal is never mistaken for a healthy one. Anything that would
create, decide, transfer, disclose or dispose now consults
`operations.reliance_block` through `auth.check_action` and is refused with `503
DEPENDENCY_UNAVAILABLE` naming the unavailable check, its detail and the incident
— while reads, the operations actions, recovery and verification exports stay
reachable so a blocked copy can be inspected and repaired. The acceptance path
is a single transaction: `POST /v1/operations/dependencies/{key}/interrupt`
records the incident, raises one alert per staffed contact in the owning and
escalating groups (computed in each contact's own time zone, across a midnight
wrap), and closes the gate; if no contact covers the moment the incident is
recorded `UNALERTED` and reliance stays blocked anyway; an e-mail never counts as
an acknowledgement, and `POST /v1/operations/incidents/{id}/close` refuses with
`409 ALERT_UNACKNOWLEDGED` until every required alert is acknowledged through a
direct channel and the closure names its evidence. Contacts carry a real test
record and fallbacks count only after a drill (stale after 180 days); the console
at `/app/operations` shows the reliance banner, the ten checks, the five signal
groups, the roster, the fallbacks and the open incidents, and its interrupt form
will not submit until the operator has reviewed which groups will be alerted
([docs/pr-32.md](docs/pr-32.md), ADR 42).

```bash
python3 -m unittest discover -s tests -v          # 1802 automated tests
python3 -m app.accessibility report               # 196/196 checks over 7 pages, RESULT PASS
python3 -m app.operations status                  # 10 dependency checks + reliance
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # core paths, including /app/operations and /app/field
```

## Implementation — PR 39: two clocks, and what has to surround them

[docs/pr-39.md](docs/pr-39.md) covers PRD §11's incident row and A20. A cyber
incident noticed at 14:00 IST is due at **20:00 IST**; an environmental notice
requiring immediate communication is due at **14:00 IST** — `None` hours, not zero,
because "at once" and "a window that has expired" are different claims — and the
two are separate rows, so notifying and closing one leaves the other exactly as it
was (`still_open`, `other_workflows_untouched`). The due time is computed once and
stored, so a later policy change cannot move a deadline that has already started,
and raising an incident stays exempt from the PR-32 reliance gate — an incident is
declared exactly when something else is unavailable.

Around that clock the row asks for five more things, each **enforced** rather than
described:

* an incident is **qualifying** only once somebody records the criteria and the
  basis (`UNDETERMINED` by default, `NOT_QUALIFYING` only with a reason, and a
  closure without a notification only through that decision — `closure_kind:
  "NO_DUTY"`);
* log retention is **versioned and dated**, resolved at the instant of the notice
  and recorded on the incident, so a later declaration cannot move a window that
  already started;
* **preservation** outlives the incident and refuses a disposal
  (`422 PRESERVATION_ACTIVE`, naming the incidents that hold the class);
* **disclosure** is per role and per field class, owned by an organisation, with
  every withheld class named and explained
  (`GET /v1/incidents/disclosure-matrix`);
* **minimisation** is enforced at collection (`422 NOTE_NOT_MINIMAL`, naming the
  class and never the value) as well as audited afterwards.

```bash
python3 -m app.incidents a20             # noticed 14:00 IST → due 20:00 IST; immediate stays immediate
python3 -m app.incidents status          # both workflows, each on its own clock
python3 -m app.incidents qualify INC-… --state NOT_QUALIFYING --ref "…"
```

([docs/pr-39.md](docs/pr-39.md), ADR 53)

## Implementation — PR 40: Field comprehension (receipt, disconnection, participation)

[docs/pr-40.md](docs/pr-40.md) describes PRD §11's field row and A21. The receipt
a phone shows at a gate is a data response: every string in `en-IN` or `mr-IN`
(no silent per-key fallback, `LOCALE_UNSUPPORTED` with the allowed list instead),
the case's status and basis, the duty contact from the operations roster, and the
official channels with the issuer, reference, version and date that make each one
official. `GET /v1/field/catalogue` reports whether every locale can render the
whole screen, key by key, so "Marathi" cannot quietly mean "Marathi with three
English labels"; the test also requires each Marathi value to be in Devanagari
*and* different from the English one.

Permission is the one thing that must not survive a disconnection, and A21 went
further than an empty indicator list: the status itself reads as permission. So
offline the receipt keeps the value as a **record** and strips every mark of
currency — `permission_indicators == []`, `permission_withheld` in the reader's
language, `status_state: "RECORDED_ONLY"`, `status_is_current: false`,
`withdrawn_offline` naming what the disconnection took away — while
`POST /v1/field/bundles` issues what the device *was* given: a digest-pinned
payload with no `permission_indicators`, no `permission_withheld` and no `status`
key at all, only `recorded_status` and `status_as_recorded_at`. An expired or
altered bundle is refused by `verify` rather than downgraded, and
`CACHE_CONTRACT` publishes both halves of the rule. `find_contact(store, at=…)`
threads the instant through to the roster (a lookup that means "now" answers
differently at 09:00 and 02:00), and outside staffed hours the answer is the next
window that opens, in that contact's own zone, then the uncovered duty groups,
then the official channel — so the receipt can report `available: false` and
still hand the user somebody to call. `/app/field` is the seventh audited core
path (196 checks) and prints the recorded-only label and the next staffed window.

Participation is computed from acts — `jointly_signed` requires a sealed revision
and a verified **authorisation** whose `revision_id` is exactly that revision —
and an uploaded receiver letter is not merely uncounted but *named* in
`excluded_artefacts` (`counted: false`, with a reason), which is the difference
between an absence and an answer. `GET /v1/projects/{id}/participation` reports
performance **by mode** (`cases`, `share`, `median_hours_seal_to_decision`,
`measured_cases`, `needs_external_action`, `slowest_mode`), with `null` rather
than `0` where nothing was measured, because a count is not a rate
([docs/pr-40.md](docs/pr-40.md), ADR 54).

```bash
python3 -m app.field a21         # the acceptance replayed as fifteen named checks
python3 -m app.field locales     # per-locale completeness of the screen
python3 -m app.field channels    # issuer, reference, version, date, staleness
```

## Implementation — PR 47: the release meeting, one summary and both organisations

[docs/pr-47.md](docs/pr-47.md) covers PRD **§30–31**: the release acceptance record
— the artefact the five gates exist to feed, and the last thing between "G1–G5 can
be signed" and "a release can be accepted". It is not prose. **A test pass is three
artefacts that agree** — the visible result, the persisted events and an independent
export, three different records, approved by somebody other than the person who ran
it — because §29 says a screenshot alone is insufficient test evidence. **A failed
test is never edited away**: a retest is a new row pointing at the failed one, so an
incomplete or failed run stays visible (§31). **A waiver is a row with a class**, and
the class belongs to the test, not to the request: false authority, lost stop
information, exposed protected records and unrecoverable evidence cannot be waived
into production, and the refusal quotes the PRD's sentence. A waivable failure still
needs a compensating control, an owner who holds the role and an expiry, and it must
appear in the summary as a known limitation with an owner and a review date — a
waiver missing from the summary is a hidden limitation.

The nine §31 fields are each checked: a build identifier that is not just the
release, an **active** policy version, `IN-MH` and nothing else, the buyer's decision
officer **and** the contractor's signatory as two people in two organisations, the
gate signatures and test rows as the artefacts, a fallback plan and a future review
date. The record refuses — in the PRD's order — while a gate is unsigned or stale, a
test is unrecorded, a Severity 0 test failed, a failure is unwaived or a waiver
expired, A14–A21 predate the last release trigger, or the matrix is incomplete. And
§30's traceability table is computed rather than remembered: 40 requirement rows, 19
acceptance tests, and the two research rows (A12, A13) marked as their own releases,
never as pilot evidence. Both organisations receive the *same* summary — rendered
from the record, byte-identical by test (ADR 61).

```bash
python3 -m app.release_acceptance pr47                    # refuse, run, waive, retest, sign
python3 -m app.release_acceptance state --release REL-…
python3 -m app.release_acceptance trace --release REL-…
python3 -m app.release_acceptance summary --release REL-…
```

## Implementation — PR 49: layer 3, an inbox for information rather than instruction

[docs/pr-49.md](docs/pr-49.md) covers PRD **§28**: the reviewed aggregate advisory
inbox — the second research layer, and the one that receives somebody else's work
instead of producing its own. R3-01 admits only a **reviewed aggregate advisory from
an authorised source**: eleven fields, a registered agreement, an approved reference,
and four refusals (`SENDER_NOT_AUTHORISED`, `ADVISORY_INCOMPLETE`,
`ADVISORY_NOT_REVIEWED`, `REFERENCE_NOT_APPROVED`). A **duplicate is replayed exactly
once** and routes nothing; a **correction supersedes** its predecessor and reaches
every earlier recipient; a **withdrawal is preserved with its linkage** and notifies
them. Both timestamps are kept — `issued_at`, `available_at`, `received_at` — because a
lead time computed from the wrong one is the failure A13 exists to catch.

R3-02 routes to the utility's **roster** duty contact and keeps the four steps apart:
dispatch, delivery, acknowledgement, resolution. Delivery is not an acknowledgement,
and a resolution without one is refused — §28's *"no unattended alert is counted as
handled"* is a refusal here, not a statistic. A link needs a reviewer's **documented
basis** and a separate sharing determination; a basis of "same site, same hour,
probably" is refused, and the schema has **no column that says a project is
responsible** (`responsible_project: None`, `responsibility_assigned: false`). R3-03
computes lead time from the timestamp available to the **recipient** — the issued time
is refused (`LEAD_TIME_FROM_ISSUANCE`) — and reports negative lead times with
`hidden: false`, unmatched episodes in their own columns, actionability over completed
reviews only, workload in staff minutes including on-call, and unattended alerts in a
column of their own.

The feed answers with §28's own sentence — **"Monitoring information unavailable."** —
whenever there is no current advisory or it is stale, and every answer carries
`affects_current_status: false`, `satisfies_passport_check: false` and
`can_remove_holds: false`. A holds snapshot before and after every feed state is
identical. Promotion is its own packet (ownership, named backups, duplicate policy,
duty hours, a direct fallback, a comparison window, a capped review burden), and layer
3 starts `DISABLED` beside layer 2 and switches independently (ADR 63).

A13 is replayed as **30 named checks**: a late advisory, then a duplicate, then a
correction, then a withdrawal, plus one advisory nobody links — one active version,
preserved correction, updated recipients, no false source claim, and one episode whose
lead time is **−8.0 hours**, reported as measured.

```bash
python3 -m app.advisory_inbox pr49                     # A13, refusals and all
python3 -m app.advisory_inbox layers                   # layer 3 beside layer 2
python3 -m app.advisory_inbox notices --site SITE-2
python3 -m app.advisory_inbox episodes --site SITE-2   # R3-03's report
python3 -m app.advisory_inbox feed --site SITE-2       # and three false flags
```

## Implementation — PR 50: the §29 acceptance suite, executed rather than described

[docs/pr-50.md](docs/pr-50.md) covers PRD **§29**: the pilot's acceptance suite.
PR-47 built the *register* — `release_acceptance.record_test` refuses a pass without
three different artefact records and an approver who is not the performer. PR-50
produces the evidence: `python3 -m app.acceptance_suite run` executes **A01–A07** on the
B-047 fixture plus a second isolated organisation (`ORG-SECOND-DEMO`, its own
preparer, its own records officer, its own project and batch) in a clean store per path,
and keeps three artefacts per path — the rendered `/app/status` result, the
`audit_events` slice compared to the expected events **in relative order**, and an
independent `FULL` export verified offline with its per-dimension verdict. A path passes
only when all three agree *and* every negative probe was refused with the code it was
expected to be refused with; a dissent is recorded as `INCOMPLETE` with the dissenting
artefact named, and an accepted negative is a `FAIL`. §29's required automation is split
into the two tiers the PRD names — `SCHEMA`, `POLICY`, `UNIT_CONVERSION`,
`CLOCK_BOUNDARY`, `AUTHORISATION` on every change; `CONTENTION` (two threads racing to
seal, one submission), `REPLAY`, `FILE_INTEGRITY` (one changed byte fails the package)
and `EXPORT` against the release candidate. The compatibility-fixture position is
**reported per supported manifest version, gaps and all**, rather than asserted, and a
run without automation is `INCOMPLETE` rather than a pass. `record_with_gate` hands the
three refs to the PR-47 register without waiving its rules.

```bash
python3 -m app.acceptance_suite run                    # seven paths + both tiers
python3 -m app.acceptance_suite run --paths A01,A02 --json
python3 -m app.acceptance_suite run --tier RELEASE_CANDIDATE
python3 -m app.acceptance_suite report --run RUN-...
```

## Implementation — PR 51: the §30 release and recovery rehearsal

[docs/pr-51.md](docs/pr-51.md) covers PRD **§30**: the release and recovery tests.
`python3 -m app.release_rehearsal run` executes **A08–A13** in a clean store per test
and keeps §29's three artefacts for each — the visible result, the persisted events and
an independent `FULL` export verified offline against a trust policy assembled from the
package's own signer and time-source keys, with the journal head as the witnessed
checkpoint. **A08** proves the verifier distinguishes four answers rather than four
failures: a removed object is `INCOMPLETE`/`MISSING_REQUIRED_FILE`, an altered byte is
`FAILED_INTEGRITY`/`DIGEST_MISMATCH`, an emptied timestamp chain or a trust source
without the signer is `INDETERMINATE_TRUST`, and an older snapshot is `HISTORICAL_ONLY`
with `freshness: historical` — a case that fails if the intact prefix reports itself
fresh. The index is repaired in the tampered copies, because otherwise the digest fails
first and masks the case under test. **A09** releases one of two holds with a documented
basis and shows the other still binding through a deletion request and a payer
termination (both `RETAINED`), retrieval still succeeding, and a `REDACTED` derivative
that carries `[WITHHELD]`, no contact value found in the full package, and
`HIDDEN_METADATA` among its omissions. **A10** restores an isolated copy with the
committed stop deleted (`BLOCKED`/`COMMITTED_STOP_MISSING`, `reopen` refused with
`RECOVERY_NOT_RECONCILED`), compares a second copy that is behind the receipts (which
reconciles *inside* the documented five-minute loss window — the comparison and its gap
are the requirement, not a block), and closes a load window with a qualified verdict and
documented targets. **A11** reads the rendered pages (196/196 structural checks over 7
pages, 200% zoom hiding no decision text), asserts the keyboard path to `Report a stop`
and a staffed, attested duty number, then interrupts `current_status`: two groups alerted,
reliance blocked, a refusal of `503 DEPENDENCY_UNAVAILABLE` naming the check, the incident
and `CONTACT_THE_STAFFED_GROUP`, reads still available, and closure only after two
call-back references. **A12/A13** run the product's own research replays and add what a
replay cannot assert about itself — authority counts unchanged, `can_issue_authorization`
false everywhere, a disabled layer refusing with `LAYER_DISABLED`, and a −8.0 hour lead
time displayed rather than hidden; `record_rehearsal` records them as `NOT_APPLIED`
because §30 makes them gates for their own research releases, not pilot claims. Eight
negatives that span releases are executed with the severity the policy applies —
daylight-saving ambiguity, adjacent intervals, a revoked invitation, an uncertain clock,
a download that rechecks entitlement, a provider retry after closure, a verifier that
stops before the retention horizon, and a waiver that cannot lower a severity-0 class or
cover another test. The retry negative **found a defect**: `exit_delivery.record_acceptance`
recomputed the delivery status without checking `deactivated_at`, so a repeated provider
call reopened a closed account and claimed a second receipt; it now keeps the account
closed, preserves the original receipt and appends no duplicate event, pinned by
`tests/test_pr28_exit.py`. Failing tests are mapped to their PR-47 failure class and the
severity policy yields `HOLD` (severity 0, not waivable), `EXPAND_AFTER_FIXES`
(severity 1) or `READY`; the ADR-01…06 decision log is printed with each default and its
reopen trigger, and `release_block` reads the final acceptance record and traceability
table from the register rather than writing its own.

```bash
python3 -m unittest discover -s tests -v           # 1861 automated tests
python3 -m app.release_rehearsal run               # A08–A13 + 8 negatives
python3 -m app.release_rehearsal run --tests A08,A09 --json
python3 -m app.release_rehearsal run --release REL-… --record --approver PER-…
python3 -m app.release_rehearsal report            # read the last run back
```

## Implementation — PR 52: §31 — who signs off, and what remains open

[docs/pr-52.md](docs/pr-52.md) covers PRD **§31**: the decision owners, their artefacts
and the defaults that hold until they sign. `python3 -m app.pilot_signoff report` prints
§31's six-row table as data — the artefacts each owner needs, the default in the PRD's
own words, the requirement rows a decision there affects and the nine capabilities it
withholds — with the readiness of each row computed from the product rather than from a
signature. Twenty probes across the six rows read the delegation roster, the discovery
record and the contact chain (EHS); retention schedules, field classification and the
exit plan (records and counsel); verified legal entities, field responsibilities and the
G5 economic basis (the sponsor); the recovery drill, a supported verifier, a passing
acceptance run and open findings (engineering); staffed windows, attested escalation
contacts, current fallbacks and the accessibility audit (operations); registered studies,
promotion packets and both layers still disabled (research). On the seeded fixture five
blocking defaults are in force and fifteen of twenty probes are present: the operations
row is the one place the product already meets its owner, and the report says so instead
of rounding it up. A probe the caller may not read becomes an absent finding, not an
exception.

`record_decision` requires §31's six fields — accountable owner with the role they hold,
evidence references, effective date, affected requirements and the test that will change
it — validates the requirements against §30's 47-row matrix and the change test against
this repository's 21 acceptance tests, and refuses a future effective date, because a plan
does not lift a default. Decisions are superseded rather than edited, a withdrawal returns
the area to its default, and a decision recorded over absent artefacts is stored as
`DECISION_LIVE_EVIDENCE_MISSING` with the default still in force. `record_baseline_update`
takes §31's five triggers — role, reporting route, policy, retention obligation, external
dependency — and computes the areas that must re-sign and the tests that will be re-run
from the §32 replay matrix and §30's acceptance table; a signed area the update touches
reads `RE_SIGNATURE_REQUIRED`, and an approval against the older baseline stops being
current. `record_approval` names only capabilities whose owner has signed over present
evidence: with none named it refuses with the open areas, their defaults and their missing
evidence; a two-party project needs a partner-side approver, and a unilateral one is
recorded with `independent_adoption: false` and §31's sentence as its claim. 64 tests in
`tests/test_pr52_signoff.py` execute the register, its refusals, the re-signature rule and
the command line; with the PR-47, PR-50, PR-51 and PR-41 suites it runs 253 tests in
117.6 s.

```bash
python3 -m unittest discover -s tests -v           # 1925 automated tests
python3 -m app.pilot_signoff report                # the six owners, defaults, open items
python3 -m app.pilot_signoff report --json
python3 -m app.pilot_signoff decision --area OPERATIONS --owner PER-… \
    --evidence ROSTER-2027 --effective-from 2026-12-01T00:00:00+00:00 \
    --requirement PR-17 --changes-when A11 --decision "…"
python3 -m app.pilot_signoff baseline --reason "…" --trigger role --requirement PR-17
python3 -m app.pilot_signoff approve --release REL-… --approver PER-…
```

## Implementation — PR 53: §31 on the wire — the pilot register as a product surface

[docs/pr-53.md](docs/pr-53.md) carries PR-52's register onto the documented API, because
§31 is a meeting: owners sign, somebody minutes the decisions, both organisations read
what is open. Twelve routes cover the state, one owner's row, the nine capabilities, the
local decisions and their withdrawal, the baseline versions and the update that puts an
area back to sign-off, the approvals and the ADR-01…06 log. Project-scoped reads require
access to that project and conceal one the caller cannot see (`404 NOT_FOUND`); the
register's own history asks for the org-level `search` action. The signature now has its
own action: `pilot_signoff` is held by the six owners' roles — `org_admin`,
`utility_decision_officer`, `records_officer`, `contractor_signatory` — and sits in
`SENSITIVE_ACTIONS`, so a decision that lifts a default always needs an MFA-verified
session. That fixed PR-52's gate in both directions: a records officer can now record
their own row, and a preparer still cannot sign at all. The owner and the recorder remain
separate fields, so a records officer may minute the EHS row and the record still says
whose decision it was. Every refusal travels intact — `409 PILOT_NOT_APPROVED` with the
open areas, their defaults and missing evidence; `422` for an unknown area, capability,
trigger or requirement, a missing field, or `limit=lots`; `403 OUT_OF_SCOPE` for a
preparer and `403 MFA_REQUIRED` for an unverified session. The `/health` release marker
moves `pr-49` → `pr-53`, and the twenty-five assertions across the existing HTTP modules
were updated in the same commit — a marker, not a behaviour. 26 tests in
`tests/test_http_pr53.py` drive a real `ThreadingHTTPServer`; with `test_pr52_signoff`,
`test_http_pr49` and `test_pr31_access` they run 168 tests in 67.2 s.

```bash
python3 -m unittest discover -s tests -v           # 1953 automated tests
curl -H "Authorization: Bearer $TOKEN" $BASE/v1/projects/$PID/pilot
curl -H "Authorization: Bearer $TOKEN" $BASE/v1/projects/$PID/pilot/areas/EHS
curl -H "Authorization: Bearer $TOKEN" $BASE/v1/pilot/decision-log
curl -X POST -H "Authorization: Bearer $TOKEN" -d @decision.json \
     $BASE/v1/pilot/decisions
```

## Implementation — PR 73: the briefing a buyer is shown, and it has no price on it

[docs/pr-73.md](docs/pr-73.md) is §04's sales surface, and the last slice of that section. A
**briefing** can only be issued against a supported claim (`BRIEFING_NEEDS_A_CLAIM`,
`CLAIM_WAS_WITHDRAWN`, `BRIEFING_NEEDS_A_SUPPORTED_CLAIM`), and it always carries the same eight
sections — the case, what was observed, the one assertion, **what is not established**, the
alternatives in recorded order ("this list is not a ranking"), the measured effort with the one-day
test, five things a reader can check, and the limits. A caller who tries to choose the sections is
`SURFACE_SECTIONS_ARE_FIXED`, because the section a seller would drop is the one that says what the
evidence does not show. A price, a fee, a quote or a discount is
`SURFACE_CANNOT_CARRY_A_PRICE`; a recommendation, score, ranking, forecast or market share is
`SURFACE_CANNOT_CARRY_A_VERDICT`, and there is no column for either. The eight sections are stored
exactly as rendered with a `sha256` over them, so a withdrawal the day afterwards does not rewrite
what the buyer was shown — reading it re-hashes the content and reports `digest_matches` — and a
correction is a later briefing that supersedes the first with a reason. `render_text()` prints the
same eight sections as the document a buyer reads. 51 tests; design decisions in
[ADR 82](docs/what-and-why/82-the-document-is-the-snapshot.md).

## Implementation — PR 72: the gap claim, which is a pointer at a replay

[docs/pr-72.md](docs/pr-72.md) records the thing §04 puts between the replay and any statement of
absence: the **gap claim**. It is a pointer, not a paragraph — it names an alternative, the replay
it stands on and the case that replay played, and the demonstrations it rests on are the replay's
observed `NOT_REPRODUCED` rows, read on every request. Nothing replayed is
`GAP_CLAIM_NEEDS_A_REPLAY`; a replay that reproduced everything (including §04's one-day
`CONNECTOR_OR_VERIFIER_FIRST` branch) is `REPLAY_DOES_NOT_SUPPORT_A_GAP`; supplying the finding
yourself is `FEATURE_ABSENCE_IS_READ_FROM_THE_REPLAY`; a score, share, forecast or rank is
`GAP_CLAIM_CANNOT_CARRY_A_VERDICT`. Of §04's four open items only feature absence has a mechanism,
so the other three cannot be asserted at all — `CATEGORY_UNIQUENESS_IS_A_MARKET_CLAIM`,
`EXCLUSIVE_DATASET_IS_NOT_OBSERVED_HERE`, `WILLINGNESS_TO_PAY_NEEDS_A_PRICE_PAID` — and the table
enforces it with `CHECK (asserts = 'feature_absence')` and `CHECK (scope = 'ONE_CASE')`, so there is
no value a market claim could be stored as. Every claim must acknowledge the three it leaves open
(`CLAIM_MUST_STATE_WHAT_IT_DOES_NOT_ESTABLISH`) and stores that acknowledgement; a withdrawal is a
later row with a required reason, and the assertion stays legible beside it. The register gains
`claims`, `gap_established_by` and `READ_THE_GAP_CLAIM`, while its own `gap_established` stays
`false`. 52 tests; design decisions in
[ADR 81](docs/what-and-why/81-a-claim-is-a-pointer.md).

## Implementation — PR 71: the replay, run on the same redacted case

[docs/pr-71.md](docs/pr-71.md) executes §04's instruction and its test. §04 says a workflow gap
exists only after the incumbent has been asked to perform the **same disputed-case replay**, so a
replay opens against an alternative on one redacted case (reference plus what was redacted, or no
replay), and its tasks are copied empty from the demonstrations the register already marked
`OFFERED` — nothing asked is `REPLAY_NEEDS_A_DEMONSTRATION_ASKED`, everything refused is
`REPLAY_NEEDS_AN_OFFERED_DEMONSTRATION`, and naming tasks at the replay is
`REPLAY_TASKS_CHOSEN_BY_THE_VENDOR`. Each task records `REPRODUCED`/`NOT_REPRODUCED`/
`NOT_ATTEMPTED` with an artefact and an `OBSERVED`/`SELF_REPORTED` observer, and effort is measured
on both sides including the incumbent's setup minutes. The disposition is **derived on every read,
never stored**: open is `NOT_RUN`; an unattempted or self-reported result is `GAP_UNPROVEN`
("a statement is not an observation"); an observed failure is `GAP_SUPPORTS_THE_PLATFORM`, the only
disposition that sets `gap_established: true`; everything reproduced in ≤ 480 minutes is §04's
`CONNECTOR_OR_VERIFIER_FIRST` — the incumbent wins and the plan says licence a connector before
funding a replacement; reproduced but slower is `GAP_UNPROVEN`, "a slower incumbent, not a gap".
Every payload keeps feature absence, category uniqueness, exclusive datasets and willingness to pay
`UNRESOLVED`, prints `does_not_show`, `decides: false` and
`not_a_purchase_recommendation: true`, and the register's own summary stays at
`gap_established: 0` while its next action becomes `READ_THE_REPLAY`. 43 tests; design decisions in
[ADR 80](docs/what-and-why/80-the-replay-is-the-proof.md).

## Implementation — PR 70: the fixtures move with the clock

[docs/pr-70.md](docs/pr-70.md) is a test-hygiene slice with no product change. At
`2027-01-01T00:00:00Z` thirteen tests failed that had passed minutes earlier: decision rows and
standing determinations recorded effective until exactly that instant, key-trust windows ending
then, and a lab report stamped "now" against a certificate that closed on 2026-12-31. The code was
right — the fixtures were asserting the calendar. `tests/clock.py` now supplies the windows
(`open_window()`, `expired_window()`, `never()`, `day()`), seventeen modules use it, historical
certificates are pinned wholly in the past, and `tests/test_pr70_clock.py` scans every test module
with `ast` to refuse a literal window that reaches into the future. 11 tests; design decisions in
[ADR 79](docs/what-and-why/79-a-fixture-with-a-timer.md).

## Implementation — PR 69: an alternative is a citation with a demonstration to request

[docs/pr-69.md](docs/pr-69.md) builds Delivery Plan §04's discipline. §04's tables look like a
competitive analysis and are not one: each row is public materials, a note about what those
materials fail to establish, and a demonstration to request against the same redacted case. So
the product records **alternatives** — an organisation-scoped register of the tools a buyer
already uses (statutory portal, CETP gate records, monitoring platform, telemetry, site paperwork,
shared portal, pretreatment software, simulation model), each with a citation and the required
`does_not_establish` sentence. Five refusals guard the boundary by field rather than by intent:
`PUBLIC_MATERIAL_IS_NOT_A_FEATURE_SET`, `MARKETING_IS_NOT_EVIDENCE`,
`FUNDING_ROUND_IS_NOT_A_CAPABILITY`, `ALTERNATIVE_CANNOT_BE_RANKED`,
`NO_FINDING_AGAINST_A_NAMED_PARTY`; and a sixth keeps a demonstration's *result* where it belongs
— `DEMONSTRATION_RESULT_NEEDS_A_REPLAY`. Nine asks use §04's own vocabulary, answered only
`OFFERED` or `REFUSED` with a reason, and every payload prints `gap_established: false` with
feature absence, category uniqueness, exclusive datasets and willingness to pay left
`UNRESOLVED`. The register starts empty on purpose: §04's rows are discovery hypotheses, and a
seeded register would make the software assert a market claim nobody checked. 47 tests; design
decisions in [ADR 78](docs/what-and-why/78-an-alternative-is-not-a-competitor.md).

## Implementation — PR 68: the README states the present once

[docs/pr-68.md](docs/pr-68.md) is a documentation slice with one line of code behind it. Sixty
`## Implementation` sections each quote the suite size of their own merge — all true when
written, collectively misleading — so the file now opens with a **Current state** block (release
marker, suite size, runtime, fixture, entry points, delivery-plan progress), a sentence saying
that everything under *Implementation* is history, and a reading order for the §03 slices.
`app.RELEASE` becomes the only place the release is spelled, `/health` serves that constant, and
`tests/test_pr68_readme.py` fails if the README names a different release, if the block drifts
below the history, if a section loses its `docs/pr-N.md`, or if the block and `docs/pr-68.md`
disagree about the suite size. The historical counts are deliberately left alone: they are
records of their own merge, and editing them to today's number would be the same error in the
other direction. 11 tests; design decisions in
[ADR 77](docs/what-and-why/77-a-live-line-beats-a-stale-paragraph.md).

## Implementation — PR 67: the offer cannot outrun the record it stands on

[docs/pr-67.md](docs/pr-67.md) carries PR-65's two interview-register boundaries — the **four
named exclusions** and the **closed-arrangement fallback** — into the artefact where they usually
dissolve: the offer. `app/offers.py`: an offer names its register, declares its basis
(`TWO_PARTY_RECORD` / `CLOSED_ARRANGEMENT_SINGLE_PARTY`) and lists its parties, and the gates are
evaluated on write **and re-evaluated on every read**, so a late change blocks the offer instead
of grandfathering it. A party who is excluded for any of the four reasons is
`OFFER_ON_AN_EXCLUDED_RECORD` (with the reason, its meaning and `what_would_change_it`, and
`FIND_ANOTHER_BUYER` / `WITHDRAW_THE_OFFER`); a `BUYER` with no recorded motive is
`OFFER_NEEDS_A_PURCHASE_MOTIVE` while an `ADVISOR` may support without one; a closed arrangement
named on a two-party offer is `CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE`, with the unknown
party in the payload. A single-party offer is allowed **if it says so**, and then every read
carries `is_two_party_clearance: false`, `supports: ["an offer on a single-party position"]` and
`does_not_support: [{what: "two-party clearance", because: "… has not been reached"}]`. The one
amendment allowed **narrows** (`BASIS_AMENDMENT_NEEDS_A_BASIS`, audited with both bases kept);
widening back is `BASIS_AMENDMENT_CANNOT_RESTORE_TWO_PARTY`. A blocked party stays on the file
with its reason; withdrawal needs a basis and keeps the row. 41 tests in
`tests/test_pr67_offers.py`; design decisions in
[ADR 76](docs/what-and-why/76-the-offer-cannot-outrun-the-record.md); `/health` moves to `pr-67`.

```bash
python3 -m app.offers open  --db sale.db --register IVR-… --ref OFR-2027-01 \
    --label "Smallest sale (fictional)" --scope "Six cases (fictional)" \
    --basis TWO_PARTY_RECORD --basis-ref "Proposal sent (fictional)"
python3 -m app.offers party --db sale.db --offer OFR-… --ref INT-01 --role BUYER \
    --evidence "Interview 2026-12-20 (fictional)"
python3 -m app.offers offer --db sale.db --offer OFR-…
```

## Implementation — PR 66: the smallest sale, rebuilt from the client's copies

[docs/pr-66.md](docs/pr-66.md) is §03's proof clause — *"Rebuild one phase's trail from the
client's redacted copies. Success criteria agreed in advance. Four deliverables. An outside
reviewer identifies the revision, the receiving party and the quantity unaided"* — turned into
refusals. `app/smallest_sale.py`: a **copy** is filed under the reference the document itself
carries (`COPY_NEEDS_A_DOCUMENT_REF`), with its revision, its parties, its direction
(`IN`/`OUT`/`NONE`/`OPENING`) and **what was redacted and why** (`REDACTION_NOT_DISCLOSED`);
a redaction over revision, quantity or receiving party is a named gap, a `PERSON_NAME` one is
not. The **trail** is a reconstruction (`is_a_reconstruction: true`) that counts each *document*
once from its latest copy, so the same movement filed twice is not counted twice, and where a
copy and the phase record disagree **the copy wins** and the difference is reported. The
**balance** is derived — opening + in − out = closing (40,000 + 12,000 − 6,000 = **46,000
litres**) — and a stated closing that disagrees is reported, never resolved. **Criteria** carry a
`satisfied_when` and a date, and one dated after the phase started is
`CRITERIA_NOT_AGREED_IN_ADVANCE`; `TBD`/`SATISFACTORY`/`GOOD` are `CRITERION_IS_NOT_MEASURABLE`;
an outcome needs its evidence. **Four deliverables** — signed offer, movement record, receiving
record, acceptance record — and a fifth is `SMALLEST_SALE_HAS_FOUR_DELIVERABLES`. An **outside
reviewer** states revision, receiving party and quantity in their own words, compared with the
copies: a colleague is `REVIEW_IS_NOT_INDEPENDENT`, help is `REVIEW_WAS_NOT_UNAIDED`, a wrong or
blank reading is `INDEX_IS_NOT_INDEPENDENTLY_READABLE` naming which question — and a refused
review is not recorded. Two copies disagreeing are both kept and closed only by a **later copy
of the same document** (`CLOSING_COPY_IS_A_DIFFERENT_DOCUMENT`, `LATER_DOCUMENT_IS_NOT_LATER`).
The report ends at `TRAIL_REBUILT_AND_INDEPENDENTLY_READ` and carries `decides: false`,
`no_verdict_on_the_client: true`. 72 tests in `tests/test_pr66_smallest_sale.py`; design
decisions in [ADR 75](docs/what-and-why/75-a-copy-is-not-an-original.md); `/health` moves to
`pr-66`. (This PR also fixes `app.demand`'s CLI error path, which printed a traceback because
`ApiError` has `body()`, not `to_dict()`.)

```bash
python3 -m app.smallest_sale open  --db sale.db --label "Phase 1 (fictional)" \
    --scope "Six cases, one month (fictional)" --client "CETP operator (fictional)" \
    --agreed-on 2026-12-01 --started-on 2026-12-05 --opening 40000 --stated-closing 46000
python3 -m app.smallest_sale copy  --db sale.db --phase SSP-… --ref C-02 \
    --document MOV-1208 --kind MOVEMENT_RECORD --revision C --date 2026-12-08 \
    --direction IN --quantity 12000 --source "Client email (fictional)"
python3 -m app.smallest_sale trail --db sale.db --phase SSP-…
```

## Implementation — PR 65: who gets the first call, and who not yet

[docs/pr-65.md](docs/pr-65.md) turns §03's survey into a plan of work — *"Five interviews, each
with evidence that the person has a real purchase motive … Leave out of the first cohort:
direct dischargers, unknown or forbidden connections, workarounds that remove the discharge, and
prospects who cannot produce auditable records"* — and is more interested in who is left off
than in who is on it. `app/interviews.py`: a register carries its purpose and a target of five
that is reported as a plan (`shortfall`, `target_is_a_quota: false`). Every person's position is
**derived**, never typed: **FIRST CALL** needs a buying role, a held interview and a motive with
its artefact — `EXISTING_SPEND`, `BUDGET_LINE`, `REQUESTED_PROPOSAL`, `NAMED_OBLIGATION` — where
`MOTIVE_NEEDS_EVIDENCE` refuses a motive with nothing behind it and `INTEREST_IS_NOT_A_MOTIVE`
refuses "they seemed positive" with `ASK_WHAT_IT_COSTS_THEM`; **NOT YET** states why
(`INTERVIEW_NOT_YET_HELD`, `ROLE_IS_NOT_A_BUYING_ROLE`, `NO_PURCHASE_MOTIVE_RECORDED`); and
**EXCLUDED** is one of §03's four named reasons with what it means and what would change it,
understood as *a statement about the record, not about the prospect*. A closed arrangement is
recorded with `known_party` / `unknown_party`, says `supports: ["a single-party position"]`, and
carries the boundary in the schema itself (`CHECK (is_two_party_clearance = 0)`); attesting the
missing half is refused on a route that only refuses —
`CLOSED_ARRANGEMENT_IS_NOT_TWO_PARTY_CLEARANCE`. The cohort is ordered by interview date, not
promise (`is_a_ranking: false`), and reports `decides: false`,
`not_a_purchase_recommendation: true`, `nobody_here_has_bought_anything: true`. 55 tests in
`tests/test_pr65_interviews.py`; design decisions in
[ADR 74](docs/what-and-why/74-a-motive-is-a-cost-not-a-compliment.md); `/health` moves to
`pr-65`.

```bash
python3 -m app.interviews register --db study.db --label "First cohort (fictional)" \
    --purpose "Decide who gets the first call, and who not yet" --as-of 2026-12-27
python3 -m app.interviews motive   --db study.db --register IVR-… --ref INT-02 \
    --kind EXISTING_SPEND --evidence "Tanker invoices (fictional)" --evidence-on 2026-12-22
python3 -m app.interviews exclude  --db study.db --register IVR-… --ref INT-04 \
    --reason DIRECT_DISCHARGE --basis "Site visit (fictional)"
python3 -m app.interviews cohort   --db study.db --register IVR-…
```

## Implementation — PR 64: demand is an intention, not a count

[docs/pr-64.md](docs/pr-64.md) takes §03's opening warning — *"CBRE's December 2026 survey
reports Mumbai as an expansion location for 83% of its surveyed operators … These are stated
intentions within a survey. They support an interview sequence. They cannot be converted into
flush counts, market share or software spending"* — and keeps the intention and the count in
separate records. `app/demand.py`: **a claim** carries its publisher, source, date, the
**surveyed base**, the statement and — required — what it does **not** support; the read
returns `supports: ["an interview sequence"]`, `is_a_count: false`, and the conversion is
refused *by name* (`INTENTION_IS_NOT_A_COUNT`, `MARKET_SHARE_IS_NOT_DERIVED`,
`SPEND_ESTIMATE_IS_NOT_DERIVED`, `PROBABILITY_IS_NOT_DERIVED`) on a route whose only
behaviour is refusing. A claim cannot source a counted input either. **A prospect list** is
arithmetic over records: accounts each carrying their source, three judged inputs each with
`source_ref` + `obtained_on` (`INPUT_NEEDS_A_SOURCE`), no silent replacement
(`INPUT_ALREADY_RECORDED` → `REPLACE_THE_INPUT`), and **a developer and its contractor counted
once** via `parent_account_ref` (`accounts_rolled_up`). §03's own arithmetic is the acceptance
test: 10 × 2 × 6 × 50% = **60 cases** = ten six-case packages at ₹1,80,000 = **₹18,00,000**,
four of ten → **₹7,20,000**. Every result is `is_a_ceiling: true`, `not_a_forecast: true`,
`decides: false`, carries §03's `before_underwriting_scale` instruction, and contains no
market share, spend or probability at all; it refuses to compute with an input missing
(`INPUTS_NOT_SOURCED`) or with no accounts. 44 tests in `tests/test_pr64_demand.py`; the
design decisions are in [ADR 73](docs/what-and-why/73-a-figure-is-not-a-market.md), and
`/health` moves to `pr-64`.

```bash
python3 -m app.demand claim  --db study.db --publisher "CBRE (fictional)" --figure 83% \
    --base "operators surveyed in India (fictional)" --statement "Mumbai named (fictional)" \
    --published-on 2026-12-18 --source "https://cbre.example/press (fictional)"
python3 -m app.demand list   --db study.db --label "Illustrative list (fictional)" \
    --as-of 2026-12-20 --fee 180000 --fee-basis "Trial fee (fictional)"
python3 -m app.demand size   --db study.db --list PLS-… --purchases 4
python3 -m app.demand convert --db study.db --claim CLM-… --to market_share   # refuses
```

## Implementation — PR 63: the case is the unit, and it is counted once

[docs/pr-63.md](docs/pr-63.md) takes §03's counting paragraph — *"use a **case** for one
physically defined batch and its linked reviews through accountable closeout … charge once
for the agreed unit, regardless of outcome. Keep a different ID for each route decision"* —
and makes the unit a record with refusals instead of a convention. `app/counting.py`: a count
stores the unit (§03's own sentence), the agreed `basis_ref`, the `package_ref` and the
outcome the case was at when it was counted. **A package is never a unit** —
`PACKAGE_IS_NOT_A_UNIT`, because one package may generate several cases; `by_package` groups
them. **Lineage decides sameness:** split, merge, continuation (another tanker trip) and
replacement stay inside the case (`LINEAGE_IS_NOT_A_NEW_CASE`, both directions), and only a
`material_change` link begins a genuinely new batch, with `separate_physical_batch: true`
recorded. **The count does not follow the outcome** — a `BLOCKED` closeout does not earn a
second charge, and the refusal names both outcomes (`OPEN → BLOCKED`); the report lists
`outcome_changed_since_count`. **"Once" is structural:** a partial unique index on active
counts makes a second active count unwritable, and withdrawal is an act with its own basis
that keeps the row visible while freeing the case to be counted again. **Route decisions keep
their ids** — two decisions on one case are two ids and still one count. Counting needs
`case_count`, an MFA-verified action held by `org_admin`, `project_admin` and
`utility_decision_officer`. 44 tests in `tests/test_pr63_counting.py`; the design decisions
are in
[ADR 72](docs/what-and-why/72-a-count-that-does-not-follow-the-outcome.md), and `/health`
moves to `pr-63`.

```bash
python3 -m app.counting cases    --db pilot.db --project PRJ-…   # every case, counted or not
python3 -m app.counting count    --db pilot.db --project PRJ-… --case BAT-… \
    --basis "Trial fee per case (fictional)" --package "PKG-PHASE-1 (fictional)"
python3 -m app.counting report   --db pilot.db --project PRJ-…
python3 -m app.counting withdraw --db pilot.db --count CNT-… --basis "counted in error (fictional)"
```

## Implementation — PR 62: what an order covers is four things

[docs/pr-62.md](docs/pr-62.md) closes the last dimension-shaped gap in §02's second row —
*"match **phase, building, process and point** to the actual order. A campus name match
cannot establish coverage for an extension."* The product matched parcel, phase, point and
stream exactly; it had nowhere to record **which building** and **which process** a document
was about, so an order for one cooling loop and a consent for a campus met at the parcel and
the assessment called that coverage. `building_ref` and `process_ref` now sit on the site
profile, on the instrument (as the order states them) and on the lead's subject, and
`SCOPE_DIMENSIONS` is **eight** — jurisdiction, holder, parcel, phase, building, process,
point, stream. Two refusals make them dimensions rather than decoration:
`BUILDING_MISMATCH` / `PROCESS_MISMATCH`, and — §02 read the other way —
`BUILDING_NOT_STATED_FOR_ACTIVITY` / `PROCESS_NOT_STATED_FOR_ACTIVITY`, because an order
for Building B does not cover a project that never says where its flush happens either. A
blank on the order stays a narrowing, never an inheritance (PR-33's rule, unchanged), and
the comparison is exact: `BLD-B` is not `bld-b`, the same choice PR-56, PR-59 and PR-60
made. A lead's subject grows to six dimensions and `APPLICABILITY_MISMATCH` names the ones
that differ with both subjects beside them. 25 tests in `tests/test_pr62_applicability.py`;
the design decisions are in
[ADR 71](docs/what-and-why/71-four-things-a-consent-names.md), and `/health` moves to
`pr-62`.

```bash
python3 -m app.leads record --db pilot.db --publisher "MPCB (fictional)" \
    --title "CAC minutes (fictional)" --retrieved-from "https://mpcb.example/x.pdf" \
    --retrieved-at 2026-12-20 --establishes "A development at Rabale (fictional)." \
    --does-not-establish "That commissioning water is accepted there." \
    --building "BLD-C (fictional)" --process "PROC-COOLING-LOOP (fictional)"
python3 -m app.leads promote --db pilot.db --lead LEAD-… --instrument INS-… --evidence EVD-…
```

## Implementation — PR 61: four parties, none inferred

[docs/pr-61.md](docs/pr-61.md) gives Delivery Plan §02's last Cheyenne distinction a row of
its own: *"an **account holder**, **contractor**, **site operator** and **notice
recipient** should be stored as different parties. The case supplies a useful dispute
exercise."* The map already had three of the four; the addressee existed only as two
columns on a notice, so a project could not say who its notices go to before somebody
drafted one — and the short path was the wrong one, serve the account holder because they
are the customer. `app/parties.py` adds `notice_recipient` as a **standing party**, named
with the basis on which notices may be served on it, and refuses to derive any of the four
from another: `same_as="account_holder"` is `422 NOTICE_RECIPIENT_INFERRED`, a
designation without a basis is `MISSING_SERVICE_BASIS`, and designating needs
`party_update` (`403 OUT_OF_SCOPE` for a records officer). `assert_serviceable` answers
`DESIGNATED` / `DIFFERENT_PARTY` / `UNDESIGNATED`, and a `formal_notice` is gated at the
commit point: served on another party it is `NOTICE_RECIPIENT_DIFFERS` unless the caller
supplies a basis, which the notice then **keeps** (`service_basis_ref`) and the audit
payload records with the state; on nobody designated it is `NOTICE_RECIPIENT_UNDESIGNATED`
rather than a fall back to whoever is convenient. A phone call is contact, not service,
and stays ungated. **An overlap is reported, not merged and not forbidden** — one identity
holding two parties returns `collapsed` with `explicit: true`, both roles counted and
`distinct_parties` beside them. 37 tests in `tests/test_pr61_parties.py`; the design
decisions are in
[ADR 70](docs/what-and-why/70-four-parties-none-inferred.md), and `/health` moves to
`pr-61`.

```bash
python3 -m app.parties separation --db pilot.db --project PRJ-… --json
python3 -m app.parties designate  --db pilot.db --project PRJ-… --org ORG-UTIL-DEMO \
    --legal-name "Utility (fictional)" --service-basis "Contract clause 12.4 (fictional)"
python3 -m app.parties check      --db pilot.db --project PRJ-… --org ORG-EPC-DEMO
```

## Implementation — PR 60: the field question that can disprove the thesis

[docs/pr-60.md](docs/pr-60.md) writes down §02's test instead of leaving it as a habit:
*"ask the commissioning lead for the last three closed-loop flush records … a redacted link
between the physical system, the identified route, the documented basis for using it, the
party accepting custody and the final quantity. A team that can already reconstruct all
three reliably in minutes may have little reason to buy."* `app/probe.py` records five
links × three records and reports a finding — `NO_RECONSTRUCTION_DIFFICULTY`,
`PARTIAL_RECONSTRUCTION`, `RECONSTRUCTION_FAILED` or `INCONCLUSIVE` — with
`not_a_purchase_recommendation: true` on every response: it **measures retrieval and
refuses to conclude about buying**. Four link states, because "we did not look" is not "it
is not there"; a found link needs a reference (`LINK_NEEDS_A_REFERENCE`). **A link is a
redacted pointer, never a document** — content/uploads/attachments are refused and no
column could hold them. **The basis link is §02's trap**: a PR-59 lead is refused
(`LEAD_CANNOT_FILL_THE_BASIS_LINK`), and an instrument the product holds is checked against
the flush date, reported as `VALID_ON_DATE` / `NOT_VALID_ON_DATE` / `NOT_CHECKED` without
editing the team's claim. **A rate is not a volume** (`600 KLD` refused, PR-35). **Fewer
than three records is `INCONCLUSIVE` with the shortfall stated**, not a quiet pass on two.
51 tests in `tests/test_pr60_probe.py`; the design decisions are in
[ADR 69](docs/what-and-why/69-a-probe-measures-retrieval-not-demand.md), and `/health`
moves to `pr-60`.

```bash
python3 -m app.probe open   --db pilot.db --basis "the last three closed-loop flush records" \
    --selection-on 2026-12-20 --lead-ref "LEAD-CONTACT-1 (redacted)"
python3 -m app.probe record --db pilot.db --probe PRB-… --label FL-1 --occurred-on 2026-11-02 \
    --minutes 12 --system TANK-L2 --route ROUTE-A --basis-ref "CTO/NAVI/124" --party "PARTY-TTP" \
    --quantity 12 --unit kL
python3 -m app.probe report --db pilot.db --probe PRB-…
```

## Implementation — PR 59: the public record is a lead, not proof

[docs/pr-59.md](docs/pr-59.md) takes Delivery Plan §02 at its word: the MPCB committee
minutes are **discovery leads**, and *"the site team must supply operative orders,
schedules, amendments and correspondence"*. Before this, a published minute and a consent
order were both "external documents" and nothing answered the reviewer's only question —
*is this proof?* — whose honest answer for a minute is *no, and it never can be*.
`app/leads.py` makes a lead its own record: **a citation with a bounded claim** (publisher,
title, item, document reference, retrieval, page — plus what it establishes **and what it
does not**, the second required, because §02's table *is* that column). **A lead satisfies
nothing, ever**: `satisfies` is `false` on every response and in every state, `cite_for`
refuses `LEAD_CANNOT_SATISFY`, and `record_official_reference(lead_id=…)` accepts the
parameter *in order to refuse it* — the minutes as "statutory basis" is the mistake the
product now names. **Promotion needs the document, the match and the date**: the supplied
copy, an instrument matching parcel, phase, point and stream (a campus name match is not
coverage), and in force on the activity date. **Validity has three answers** —
`VALID_ON_DATE`, `NOT_VALID_ON_DATE`, `VALIDITY_UNSTATED` — because "the document states no
validity" is an absence, not an expiry. **Contradictions are flagged, never resolved**:
both documents kept, the disagreement named, closure only by a later document. And **no
named company is a customer or a violator** — no column for it, and a body carrying one is
refused. 52 tests in `tests/test_pr59_leads.py`; the design decisions are in
[ADR 68](docs/what-and-why/68-a-lead-is-a-citation-not-a-conclusion.md) — *a lead is a
citation, not a conclusion* — and `/health` moves to `pr-59`.

```bash
python3 -m app.leads record --db pilot.db --publisher MPCB --title "6th CAC minutes" \
    --document-ref MPCB-CONSENT-0000215272 --retrieved-from "…" --retrieved-at 2026-12-20 \
    --establishes "…" --does-not-establish "…"
python3 -m app.leads valid-on --db pilot.db --lead LEAD-… --on 2026-06-01
python3 -m app.leads summary  --db pilot.db
```

## Implementation — PR 58: evidence levels as a machine-readable scale

[docs/pr-58.md](docs/pr-58.md) closes the last item the §01 review left open: *"evidence
levels as a machine-readable scale instead of prose"*. Every fact a level needs was
already recorded — scan cleared, fields accepted by a named person, an in-scope
attestation, a verified external signature, open deficiencies — but no scale existed:
the words "evidence level" appeared nowhere in the PRD, the delivery plan or the code,
so a report had to re-implement the mandatory-evidence test and read its blocker codes,
and a human wrote prose. `app/evidence_levels.py` is the scale: **`E0_HELD`** (bytes and
digest held), **`E1_CLEARED`** (import scan cleared), **`E2_FIELDS_VERIFIED`** (a named
person accepted the fields against the original), **`E3_ISSUER_SCOPE_VERIFIED`** (an
independent verifier established the issuer's claim at report level) and
**`E4_EXTERNALLY_SIGNED`** (an independently verified external signature). **Each rung
says what it asserts and what it does not**, and no rung claims accuracy, admissibility
or weight — the forum decides those. **A level is derived, never declared**: no table of
grades, no field to set, and the person and moment come from the audit journal. **The
rungs are a set, not a score**: the projection reports the top rung *and the holes
beneath it*, and `meets` is cumulative, so a signature cannot buy past an unreviewed
file; there is no percentage, because a confidence number would be invented.
**Currency sits beside the level**: supersession, rejection and an open deficiency change
use, not history, and a superseded report keeps every check it passed — it is still
evidence of what was submitted (PRD §05). **It is load-bearing**: a PR-11 rule may name
`min_evidence_level`, and the mandatory test reports `EVIDENCE_BELOW_REQUIRED_LEVEL` with
the level it saw, the level it needed and the next action; off-scale names, numeric ranks
and the parameter on any other evaluator are refused. §01's register listing now counts
the ladder per case. 49 tests in `tests/test_pr58_evidence_levels.py`; the design
decisions are in [ADR 67](docs/what-and-why/67-a-level-records-a-check-not-a-grade.md),
and `/health` moves to `pr-58`.

```bash
python3 -m app.evidence_levels scale  --db pilot.db
python3 -m app.evidence_levels show   --db pilot.db --evidence EVD-…
python3 -m app.evidence_levels ladder --db pilot.db --batch BAT-…
curl -s $BASE/v1/evidence-files/$EVIDENCE/level | jq '.level, .holes, .next_action'
```

## Implementation — PR 57: a change of plan as a first-class business outcome

[docs/pr-57.md](docs/pr-57.md) closes the half of Delivery Plan §01 that had no record
at all: *"record a refusal or change of plan as a valid business outcome"*. A refusal has
been a decision intent since PR-16/17; a change of plan existed only as prose
(`execution_reports.deviations_text`), as a revision's `change_reason` and as a
`DOCUMENTED_CHANGE` litre bucket — none of which says what the plan was, what it became,
who decided it, or whether the case can still be read as evidence for the plan it was
sealed under. `app/plan_changes.py` records exactly that. **The plan is cited, not pointed
at**: the change stores a frozen copy of the sealed packet's plan beside the digest it was
read from and never edits the packet. **The kind decides the fields**: `DIVERTED`,
`RESCHEDULED`, `QUANTITY_REVISED`, `ABANDONED` and `REVERTED_TO_PLAN`, each with what it
requires and nothing else — a rate is not a volume, zero is an abandonment, an abandoned
plan takes no new destination, and a change that changes nothing is refused. **A fact is
recorded and what it cannot prove is named**: an unproved destination, an unresolvable
authority reference, a date outside the authorisation window, a decision that predates the
change and reports that do not yet show it, each with its next action. **What was known
when is computed** from the case's own execution reports, so a late change cannot be
declared pre-authorised. **It is not a decision**: `changes_status` is false, the core
status is untouched, and the plan endpoint says `status_applies_to: SEALED_PLAN` — a case
whose plan was diverted, re-quantified or abandoned is no longer evidence for the plan it
changed from (PRD §25). §01's register listing now carries the plan actually in force and
the count of cases that are not evidence for the one they were sealed under. 44 tests in
`tests/test_pr57_plan_changes.py`; the design decisions are in
[ADR 66](docs/what-and-why/66-a-changed-plan-is-still-a-plan.md), and `/health` moves to
`pr-57`.

```bash
python3 -m app.plan_changes record --db pilot.db --batch BAT-… --kind DIVERTED \
    --destination "Outfall B (fictional)" --reason "utility asked for a diversion" \
    --decided-by-org ORG-UTIL-DEMO
python3 -m app.plan_changes plan --db pilot.db --batch BAT-…
curl -s $BASE/v1/projects/$PROJECT/cases | jq '.plan_changes, .cases[].plan'
```

## Implementation — PR 56: the returned handover file

[docs/pr-56.md](docs/pr-56.md) closes the other half of Delivery Plan §01: the first
customer should be able to show *a returned handover file*, and the reviewer's answer
could only enter the product as a receipt reference (PR-13), item-level questions
(PR-14) or a regulator-issued native artefact (PR-38). `app/handover.py` files the file
itself. **The file has to identify its packet**: a returned manifest must state the
digest it answers, so a file without one is `RETURNED_PACKET_UNIDENTIFIED` and a file
naming a different packet is `RETURNED_FOR_ANOTHER_PACKET` with both digests — the
alternative is one packet's refusal filed against another packet's acceptance. **Our own
packet is not a return**: the bytes are digested against every rendering the product can
emit, so handing back the sealed manifest marked "accepted" is
`RETURNED_FILE_IS_THE_OUTBOUND_PACKET`. **The recorder is not the issuer** (a contractor
cannot return its own submission), and a return cannot precede dispatch. **The claim is
not a decision**: `accepted` / `accepted_with_queries` / `refused` / `no_decision_yet`
are stored beside a snapshot of what the register actually held — receipt, decisions,
open questions — and the disagreement is reported with its next action
(`RECORD_THE_DECISION`, `REVIEW_THE_CLAIM`), while every answer carries
`changes_status: false` and no decision, signature or submission row is written. **A line
we never sent is kept and refused** (`RETURNED_ITEM_NOT_IN_PACKET`), and a claim that an
artefact was queried does not become a question in a reviewer's name. The receipt stays
its own fact: filing alone records none; a supplied reference goes through
`submissions.record_reviewer_receipt` with its own refusals. The same bytes are one
return, and `GET /v1/projects/{id}/returns` also reports dispatched packets with no
return. 44 tests in `tests/test_pr56_handover.py`; the design decisions are in
[ADR 65](docs/what-and-why/65-a-returned-file-is-a-claim.md), and `/health` moves to
`pr-56`.

```bash
python3 -m app.handover record --db pilot.db --submission SUB-… --file returned.csv \
    --issuer ORG-UTIL-DEMO --outcome accepted --digest 8e77ee…
python3 -m app.handover list   --db pilot.db --project PRJ-…
curl -s $BASE/v1/projects/$PROJECT/returns | jq '.count, .outstanding'
```

## Implementation — PR 55: reading the customer's own commissioning register

[docs/pr-55.md](docs/pr-55.md) closes the first half of Delivery Plan §01: the first
customer should be able to *show an actual commissioning register*, and the product
could produce one per case but could not start from one. `app/register.py` reads a
sheet the customer already uses. **The file is evidence**: the digest of the bytes,
the site label, the headers that could not be mapped and every cell exactly as sent
are stored against the rows they became, and a refused row stays in the table with
its reasons — an importer that silently drops a line is indistinguishable from one
that never saw it. **Nothing is manufactured**: each row becomes a *draft* case
through `cases.create_batch` + `cases.set_quantity`, so PR-05 identity, PR-06
quantity capture and the audit journal apply as they do to a typed case, and no
submission, signature, approval, closeout or snapshot is created. **A site label has
to be proved** against the project name, the facility id or a bound asset id, so a
file for another site is refused before a row is read and a row naming another site
is a refused row. **Blanks are not values**: absent columns are named, `unknown` is a
stored outcome, a blank outcome is refused with `OUTCOME_NOT_RECORDED`, and
`declined` is mapped to `refused` visibly on the row. **The same bytes are one
import** (content digest, with a caller's digest checked rather than trusted) and a
dry run creates nothing. `GET /v1/projects/{id}/cases` is the other half: every case
with §01's attributes, its provenance, and `unrecorded` — how many imported cases
cannot answer phase, route, acceptor, evidence, date or outcome. The design decisions
are in [ADR 64](docs/what-and-why/64-a-sheet-is-not-a-record.md). 53 tests in
`tests/test_pr55_register.py`; the full suite is 2031 tests in 792 s, and `/health`
moves to `pr-55` (PR-54 had left the marker stale at `pr-53`; the 26 test files that
pin it are updated here, one of them to compare the source against the response
instead of a literal so the next bump does not break it).

```bash
python3 -m app.register import --db pilot.db --file register.csv --site TTC-DC1
python3 -m app.register import --db pilot.db --file register.csv --site TTC-DC1 --dry-run
python3 -m app.register cases  --db pilot.db
curl -s $BASE/v1/projects/$PROJECT/cases | jq '.unrecorded, .by_outcome'
```

## Implementation — PR 54: the register on a page, signed by its owner, gating the display

[docs/pr-54.md](docs/pr-54.md) closes the three limits PR-52 and PR-53 named for
themselves. **The page**: `/app/pilot` is a core path — in `ui.PAGES`, in `ui.CORE_PATHS`,
inside §29's accessibility audit — rendering §31's six owners, their artefacts, the default
that holds while they are unsigned, the baseline version and ADR-01…06 with its reopen
triggers, from the register's own data so it cannot drift from the API. It exposes no case
data and carries one real control: a labelled project field and a button that reads
`GET /v1/projects/{id}/pilot` with the demo session into a `role="status"` region. The
audit now reports **8 pages and 224 checks, all passing** (was 7 and 196). **The
signature**: a local decision is signed by its accountable owner — `record_decision`
refuses a decision minuted on somebody else's behalf with `422 NOT_THE_OWNER`, naming both
people, and the CLI gained `--person` so it signs as the owner it names. Withdrawal stays a
stop rather than a signature, and remains audited. **The display gate**:
`pilot_signoff.display_gate` reads the EHS row and returns `CURRENT_DECISION` or
`HISTORICAL_REPLAY_ONLY`; `status.compute_status` now carries `display_mode`,
`presented_as` and a `current_decision_display` block, `list_statuses` carries the mode per
case, and snapshots record the mode they were taken under. On the seeded fixture the answer
is the historical replay; signing the EHS row over present evidence switches it to a
current decision, and a withdrawal or a baseline update returns it. The status *meaning* is
untouched — the gate adds facts rather than rewriting what the authority tests assert. 23
tests in `tests/test_pr54_register.py`; with the PR-47, PR-50, PR-51, PR-52, PR-53 and
status/accessibility suites, 279 tests in 139.2 s.

```bash
python3 -m unittest discover -s tests -v           # 1978 automated tests
python3 -m app.pilot_signoff report                # the register, as before
python3 -m app.pilot_signoff decision --area EHS --person PER-FARAH-DEMO \
    --owner PER-FARAH-DEMO --owner-role org_admin --evidence INSTRUMENTS-2027 \
    --effective-from 2026-12-01T00:00:00+00:00 --requirement PR-33 \
    --changes-when A14 --decision "…"
curl -s $BASE/v1/batches/$BATCH/status | jq .display_mode
```

## Implementation — PR 48: layer 2, an advisory that abstains and cannot move a status

[docs/pr-48.md](docs/pr-48.md) covers PRD **§26–27**: the bounded planning-study
advisory — the first research layer, and the first thing in this repository that is
allowed to be *useful* rather than authoritative. R2-01 installs a licensed,
expert-approved, **non-biological** reference with its scope, assumptions,
limitations, reviewer, cost and source rights; **a licence for the export is not a
licence for the derived use**, and a target shaped like a safety probability is
refused in the PRD's own words. R2-02 compares the approximation against both the
reference and a transparent baseline, on scenario families partitioned whole with
later periods held out: a family in two partitions invalidates the comparison rather
than being reported with a warning, and a missed tolerance is **recorded** as `HOLD`
because a measured failure belongs in the quality report. R2-03 computes the interval
as split-conformal arithmetic — `ceil((n + 1) × level)`; at `n = 99`, `0.9` that is
rank 90, and §27's worked example comes out `[5.0, 11.0]` — and when the rank exceeds
`n` it withholds the interval instead of clamping it, because the honest statement is
"this calibration cannot support that level", not "uncertainty is zero".

R2-04 is one disposition per advisory and **abstention as a first-class outcome**:
`ELIGIBLE_FOR_REVIEW`, `HOLD`, `REFER_FOR_TREATMENT_AND_RETEST`, `ABSTAIN`. Reasons
outrank everything, a covering hold outranks the advisory (`RULE_OR_HOLD_PRECEDENCE`),
and a deadline inside the interval produces §27's sentence — *request a reviewer
estimate* — rather than a number with a caveat underneath it. When it abstains its
`interval` is `None`, never widened and never zero. `can_issue_authorization` is
false in every record the module writes, and `next_task` is always something a person
does.

A12 is replayed as **33 named checks**: a new site, a new revision of an old site, a
stale calibration, missing evidence and a deadline inside the interval each abstain
with their own reason, while an authority-table row count before and after a
supported advisory, four abstentions, a hold, a referral and two disagreements is
**identical** — and `app/planning_study.py` imports no module that can write a status,
which a test parses its import list to keep true. Both layers start `DISABLED` and
switch independently; promotion needs a twelve-field packet, an independent reviewer
and a passing evaluation, and runs `SHADOW` until field validation earns a
`LIMITED_DISPLAY`. A reviewer's disagreement keeps both views and is never training
truth; a **confirmed** rule violation disables the display until independent review
(ADR 62).

```bash
python3 -m app.planning_study pr48                      # A12, refusals and all
python3 -m app.planning_study layers                    # both layers, and why they are off
python3 -m app.planning_study advisories --batch BAT-…
python3 -m app.planning_study bound --cases 30          # 0.095, never zero
```

## Implementation — PR 46: G5 next project, what was delivered and what was earned

[docs/pr-46.md](docs/pr-46.md) covers the PRD's **G5, next project** row — the
last of the five gates. G1–G4 attested a project's work; G5 attests its **terms**,
so its four items are observed rather than summarised. **Exact case counts by
participation mode** are whole numbers that reconcile with the cases and sum to
them, with an uploaded receiver letter named `counted: false` (A21). **Measured
burden** is minutes per organisation per case, waiting recorded *beside* the effort
and out of it, abstentions kept in the denominator, and a declared baseline that is
missed **failing** the item with the hurdle named — a burden that was estimated is
not a measurement. **Price realised** charges only jointly signed cases under a
versioned term, reports `null` rather than `0.00` where nothing was counted, and
checks that the price was agreed *before* the first counted case was sealed: a
price negotiated against a result is not one that was realised. **The next
project's policy approval** requires an active policy approved by somebody other
than its author, a named receiver mode, A14–A21 carried into the next release, and
an inheritance check that is temporal rather than empty — nothing on the next
project predates it, nothing is shared with the one being closed, so structure and
fixture logic travel and no prior site's discharge permission does (ADR 60).

G5 follows G4's rule on `NOTHING_TO_CHECK`: a project with no case has no delivery
to measure, and the record says so instead of printing a zero. A failing claim
refuses the signature with `G5_EVIDENCE_INCOMPLETE` naming the items and both
owners (`POST /v1/projects/{id}/next-project/terms`, `POST …/burden`,
`POST …/next-project`, `GET …/next-project/g5`).

```bash
python3 -m app.next_project pr46               # observe, refuse, agree, measure, sign
python3 -m app.next_project snapshot --project PRJ-…
python3 -m app.next_project g5 --project PRJ-…
```

## Implementation — PR 45: G4 shadow observation, what the arrangements showed

[docs/pr-45.md](docs/pr-45.md) covers the PRD's **G4, shadow observation** row.
Every earlier gate looked at a case; G4 looks at the system the case is processed
by, so its seven items are **observed** rather than looked up: **A20**'s separated
incident clocks (no shared clock, no overdue incident, no undetermined incident
read as "no duty", retention declared), **A21**'s offline receipt (every locale
rendering, no English fallback, permissions withdrawn offline, the duty contact
found at an unstaffed hour), the **contact drill** (attestation inside 180 days,
performer and approver named, staffed or backed up), the **notification clocks in
force**, **language comprehension** of the whole screen, the **availability
fallback** behind each dependency (declared, drilled, passed, not lapsed), and the
**unresolved issues register** — the open follow-up windows, operations incidents
and reliability defects, each with the owner who can close it, the step that does,
and whether it is past its review point. The register is checked against its
sources, not against itself.

G4 follows **G2's** rule rather than G3's: an item that examined nothing is named
in `nothing_checked` and does **not** block — an incident clock cannot be watched
running in a month with no incident, and a gate that could not be signed without an
incident would teach an organisation to raise one (ADR 59). What blocks is an
arrangement the observation watched **fail**: `G4_EVIDENCE_INCOMPLETE` names the
items and the two owners. Recording is a measurement, not a permission
(`never_grants_permission`), and it cannot be taken during an outage: the grant
consults `operations.reliance_block`, so an observation while a blocking dependency
is down is refused with `503 DEPENDENCY_UNAVAILABLE` (`POST
/v1/projects/{id}/shadow-observation`, `GET …/shadow-observation/g4`).

```bash
python3 -m app.shadow_observation pr45         # observe, refuse, repair, sign
python3 -m app.shadow_observation snapshot --project PRJ-…
python3 -m app.shadow_observation g4 --project PRJ-…
```

## Implementation — PR 44: G3 signed history, what the archive showed

[docs/pr-44.md](docs/pr-44.md) covers the PRD's **G3, signed history** row, built
by *examining this case* rather than by naming four items. **A19** reads the PR-38
section 63 inventory: every artefact as its own object, an external artefact whose
issuer is not its recorder, verification by somebody other than the recorder, and
an unverified artefact failing instead of passing quietly. **A verified native
document** must be a real container — media type, certificate-chain digest,
retained bytes — verified by an independent person (`VERIFIER_MUST_DIFFER`).

The **deliberately incomplete package** is a negative control: the archive is
built and verified (`VERIFIED_WITHIN_SCOPE`), one file is removed, and the
verifier must come back `INCOMPLETE` naming it. The two outcomes must *differ* —
a detector nobody has tripped is a hypothesis (ADR 58). **The proof history
survives withdrawal** because a withdrawal is a new record, not an edit: the
decision stays on file with `verification_status` `verified`, its reliance
becomes `withdrawn`, the audit trail keeps both events, and an archive built
afterwards still carries both and still verifies.

An item that examined nothing **blocks** G3 (`G3_EVIDENCE_NOT_RUN`) — a records
reviewer cannot attest an archive they never looked at, which is where G3 is
stricter than G2. Recording is an archivist's act (the export grant), and the
record never performs a withdrawal: withdrawing stays somebody else's choice
(`POST /v1/projects/{id}/signed-history`, `GET …/signed-history/g3`).

```bash
python3 -m app.signed_history pr44            # examine, refuse, repair, sign
python3 -m app.signed_history snapshot --project PRJ-…
python3 -m app.signed_history g3 --project PRJ-…
```

## Implementation — PR 43: G2 core workflow, the executed result

[docs/pr-43.md](docs/pr-43.md) covers the PRD's **G2, core workflow** row. Its
eight items are not facts to look up — they are things that run — so all eight are
executed against the case and the record carries what they found:
**A14** instrument validity and scope, **A15** the three obligations per stream,
**A16** grouping, units and every stored reporting window recomputed, **A17**
custody and destination proof, **A18** scan, review and laboratory recognition.
A verdict is `PASS`, `FAIL`, or `NOTHING_TO_CHECK` — and the third is not a pass:
a case with no evidence files lists `a18_result` under `nothing_checked`, so a
signature never implies a laboratory was examined
(`POST /v1/projects/{id}/workflow`, `GET …/workflow/g2`).

**Field mappings** declare source→canonical with a transform from a closed list
and their **coverage is computed** — a required field with no source is
`missing`, two sources for one field is `MAPPING_TARGET_DUPLICATE`. The
**effective-date tests** run against real boundaries: printed validity inclusive
at both ends, gone the day after, local midnight for the reporting day, half-open
windows, and a determination or a cancellation recorded as *skipped with its
reason* rather than asserted either way. The **reconciliation** compares two
routes that can disagree — the consignment column summed by hand against the
balance arithmetic — and reports the custody module's bucket split only as
reported, not relied upon, because that identity holds by construction
(ADR 57).

G2 sets `requires_refs`: a signature on item names alone is
`GATE_EVIDENCE_UNRESOLVED`, a failing record is `G2_EVIDENCE_INCOMPLETE` naming
the items and the roles who own them, and a superseded record is
`GATE_EVIDENCE_STALE` with the current one named.

```bash
python3 -m app.workflow pr43                       # the results, the refusal, the repair
python3 -m app.workflow snapshot --project PRJ-…
python3 -m app.workflow g2 --project PRJ-…
python3 -m app.workflow reconcile --batch BAT-…
```

## Implementation — PR 42: G1 discovery, the record the gate is signed against

[docs/pr-42.md](docs/pr-42.md) covers the PRD's **G1, discovery** row. G1 asked
for six item names; a signature carrying the six strings proved nothing about
which entity, which phase, which instrument or which route. The six facts are now
a versioned record (`discovery_records`, `POST /v1/projects/{id}/discovery`) —
holding entity, phase, basis, receiver mode and accepted route — superseded
rather than edited, and **G1 cites it**: `evidence_items` carries one reference
per item, `GET /v1/projects/{id}/discovery/g1` returns the refs to cite, and a
signature on item names alone is refused (`GATE_EVIDENCE_UNRESOLVED`).

The row's "**or**" is exclusive: instruments *and* an exemption is
`BASIS_AMBIGUOUS`, neither is `BASIS_MISSING`, and the branch the "or" excludes
is not counted as a gap. Instruments are resolved against `instruments`
(`INSTRUMENT_NOT_CURRENT` for cancelled or superseded), the route against PR-34's
seven routes and the official channels (`REPORTING_ROUTE_CHANNEL_UNSUITABLE` for a
grievance mailbox, `REPORTING_ROUTE_STALE` when the reference has not been checked
in a year). A gate citing a superseded record is `GATE_EVIDENCE_STALE` with the
record that replaced it named; `release_state()` shows what every gate cited
([docs/pr-42.md](docs/pr-42.md), ADR 56).

```bash
python3 -m app.discovery pr42                 # the record, the gate, the supersession
python3 -m app.discovery snapshot --project PRJ-…
python3 -m app.discovery g1 --project PRJ-…
```

## Implementation — PR 41: the minimum production decision record, and gate evidence by owner

[docs/pr-41.md](docs/pr-41.md) covers PRD §32's two requirements after PR-40. A
case now carries **one row per required decision** — site, network and receiver —
with the legal entity, acting role, decision type, verified source, controlling
clause, physical scope, reporting basis, effective time, current validity, open
conditions, receiver evidence mode, status reason and next reviewer
(`GET /v1/cases/{id}/decision-record`). Each row references the case's **current**
proposal or a standing determination that actually applies (`PROPOSAL_NOT_CURRENT`,
`STANDING_NOT_APPLICABLE`, `REFERENCE_REQUIRED`), and a row against an older
proposal is returned as excluded rather than silently re-used.

The PRD's own example is the test: a current site consent, a network agreement and
a missing receiver row produce a summary that shows the two approvals **beside**
the missing record and hands the next task to `destination_operator`
(`VERIFY_RECEIVER_SCOPE`). Each obligation carries `satisfied_by` *and*
`not_satisfied_by`, so re-recording the site consent leaves the summary exactly as
withheld as it was — one mandatory row with unknown status means
`EXTERNAL_SUMMARY_WITHHELD`, never a softened positive.

**Gate evidence by owner**: G1–G5 each name the roles that may sign and the record
they demand, as data. The accountable role signs or nobody does
(`GATE_REVIEWER_NOT_ACCOUNTABLE`), a gate cannot pass on a partial or padded
record (`GATE_EVIDENCE_INCOMPLETE`, `GATE_EVIDENCE_UNRECOGNISED`), one person
cannot be two signatures (`SAME_PERSON_CANNOT_HOLD_TWO_ROLES`), a role signs once
(`GATE_ROLE_ALREADY_SIGNED`), and G3's reviewer cannot be the person who sealed
the case (`GATE_SIGNER_IS_RECORDER`). A release goes `READY_FOR_RELEASE` only when
every gate has every required role and item; `RELEASE_CHANGE`, `NEW_STATE` and
`MATERIALLY_DIFFERENT_RECEIVER` make the earlier evidence stale and put it back on
`HOLD` with **A14–A21** listed by name and by the module that replays each.
`structure_template()` / `POST /v1/projects/from-template` reuse structure, party
roles, field mappings and fixture logic, and inherit **no** instrument,
authorisation or decision row (`inherited_counts` all zero, a new case reporting
three `UNKNOWN` rows) ([docs/pr-41.md](docs/pr-41.md), ADR 55).

```bash
python3 -m app.decision_record pr41     # the example, the gates, the re-run
python3 -m app.decision_record gates --release REL-1
python3 -m app.decision_record rerun    # A14–A21 and the three triggers
```

## §01 / §14 conformance: the withdrawal record and the supersession chain

A signed passport can now document a **withdrawal** as clearly as a refusal or an
authorisation. `decision_withdrawals` is its own signed record: it names the
decision it withdraws, must come from the issuer that issued it (a different
authority is `ISSUER_MISMATCH`), may only target a verified authorisation
(`DECISION_NOT_VERIFIED`, `ONLY_AUTHORISATION_CAN_BE_WITHDRAWN`), is verified by
an officer who is not the issuer, and is the only thing that removes the
authorisation from the status computation — which then adds
`EXTERNAL_AUTHORISATION_WITHDRAWN` and keeps the decision and the withdrawal in
the histories. `POST /v1/decisions/{decision_id}/withdraw`,
`GET /v1/decisions/{decision_id}/withdrawals`,
`GET /v1/decision-withdrawals/{id}` and
`POST /v1/decision-withdrawals/{id}/verify` expose it; the recorder can still
never be the issuer (ADR 45).

§14's invariant — "a later decision references the previous one and carries its
own authority" — is now a column, not an assumption:
`decisions.supersedes_decision_id`, accepted on `POST /v1/decisions`. The
previous decision must exist, be verified, be on the same batch and have no
successor of its own (`SUPERSEDES_UNKNOWN`, `SUPERSEDES_NOT_VERIFIED`,
`SUPERSEDES_OTHER_BATCH`, `ALREADY_SUPERSEDED`); the successor names its own
issuer and reference rather than inheriting them. A superseded decision stops
carrying the case — it leaves `applicable_authorisations` before refusals and
authorisations are classified — while `status.decisions.superseded` reports the
chain (`decision_id` → `superseded_by`) and both records stay readable
([docs/section-01-conformance.md](docs/section-01-conformance.md), ADR 46).

## Implementation — PR 33: Instrument scope (six dimensions, five states of validity)

[docs/pr-33.md](docs/pr-33.md) describes PRD §06/§32's instrument row and A14. An
instrument is now scoped on **jurisdiction, holder, parcel, phase, point and
stream**, and every dimension is checked before it may satisfy an obligation: a
blank jurisdiction, holder or parcel is reported (`JURISDICTION_UNSTATED`,
`HOLDER_UNSTATED`, `PARCEL_UNSTATED`) rather than inherited, and a stated one must
match the proposal (`…_MISMATCH`). Validity is a state with a reason —
`WITHIN_PRINTED_VALIDITY`, `CONTINUING_VALIDITY_DETERMINED`,
`EXPIRED_SCOPE_DETERMINATION_REQUIRED`, `UNRESOLVED_TRANSITION`,
`CONTINUING_VALIDITY_DETERMINATION_REQUIRED`, `VALIDITY_MODE_UNRESOLVED` — and a
blank expiry is `BLANK_EXPIRY_NEVER_PASSES` with no cure at all, not even a
determination. Supersession is a two-way relation (the successor names the
predecessor; the predecessor records `superseded_by`), only the issuing authority
may replace its own act, and a cancelled order is replaced by a fresh basis
rather than continued by a successor (`CANNOT_SUPERSEDE_CANCELLED`).
Cancellation is an act with a basis (`POST /v1/instruments/{id}/cancel`), not a
status a caller may write; it outranks a determination. An exemption is a species
of instrument — scoped, printed, cancellable — that satisfies the site dimension
and nothing else, and never outranks a verified prohibition. An expired order
with a renewal in train is `UNRESOLVED_TRANSITION` until a determination names
*that* transition. The seeded pilot carries A14 end to end: a CTO printed
2019–2020, the generic continuing-validity note, a renewal-pending order and an
exemption cancelled by its issuer, so `python3 -m app.authority instruments`
refuses with exit 3 until the reviewer records a documented determination
([docs/pr-33.md](docs/pr-33.md), ADR 47).

```bash
python3 -m app.authority instruments            # six-dimension scope + validity, exit 3 while unestablished
python3 -m app.authority scope                  # route assessment, dimension by dimension
python3 -m app.authority determine INS-… --basis-ref "Determination …"   # the A14 cure
python3 -m app.authority history INS-…          # the supersession chain
```

## Implementation — PR 34: Route obligations (three dimensions, three supports)

[docs/pr-34.md](docs/pr-34.md) describes PRD §06/§32's route-obligation row and
A15. Site, network and destination are evaluated independently — each with its
own `outcome`, `mode`, `reasons` and `supports[]` — and three kinds of support are
kept apart rather than folded into one "satisfied": an instrument-backed finding;
a **standing basis** that covers a class of events inside its own validity window
(`STANDING_BASIS_UNVERIFIED`, `STANDING_BASIS_OUT_OF_WINDOW`,
`DOCUMENT_SCOPE_MISMATCH`); and an **event-specific decision** that covers
exactly one event and may refuse it (`EVENT_REFERENCE_REQUIRED`,
`EVENT_DECISION_OTHER_EVENT`, `EVENT_SPECIFIC_REFUSAL`). A refusal outranks a
standing basis for that event but never a prohibition. A **verified
inapplicability** is a finding plus a second officer's confirmation
(`INAPPLICABILITY_UNVERIFIED` until then; `403 VERIFIER_MUST_DIFFER` if the
recorder tries), through the new `finding_verify` action held by the decision
officer and the records officer. A verified prohibition forces `HELD` over any
positive reply, and the reasons of that reply are preserved beside it — missing
baselines are now named for every dimension whatever the overall status. The
seeded pilot carries A15 as written: membership, connection and a domestic-STP
order with no industrial scope, staying `REVIEW_REQUIRED`, alongside a standing
basis recorded but not verified, an event decision for one fictional event and an
inapplicability awaiting its second officer
([docs/pr-34.md](docs/pr-34.md), ADR 48).

```bash
python3 -m app.authority scope                              # three dimensions + supports + every reason
python3 -m app.authority scope --event-ref "EVT-DEMO-1 (fictional)"   # one event's decision applies
```

## Implementation — PR 35: Quantities and time (the text as written, the day as lived)

[docs/pr-35.md](docs/pr-35.md) describes PRD §20/§21's quantities-and-time row and
A16. A quantity is stored as the text as written *and* its canonical litres, and
every read path returns both: a batch opening of `1,20,000 L` reads back as
`1,20,000 L` with `120 kL` and `120 m³` beside it (`quantity_view`), and malformed
western grouping is refused rather than corrected — a repaired number is a
different number. A rate is never substituted for a quantity:
`120 KLD` parses as a rate with no litres and any quantity position refuses it
with `422 RATE_IS_NOT_A_QUANTITY` naming the raw text, the rate unit and
`interval_required_for_a_rate`; it becomes a volume only across an interval
somebody stated (`rate_for_window`, `derive_volume_from_rate`). Instants are
stored in UTC and rendered in IST — `07 Oct 2026 16:40 IST` is
`2026-10-07T11:10:00Z` — and each execution report records the local reporting
window it belongs to at write time (`reporting_day`, `window_start_utc`,
`window_end_utc`), so a 00:10 IST receipt is filed on that local day rather than
on the previous UTC one; `in_window` is half-open, and a report spanning local
midnight says `crosses_local_day: true` instead of leaving it to be inferred. The
phone's receipt names its reporting day and shows the grouped volume
([docs/pr-35.md](docs/pr-35.md), ADR 49).

```bash
python3 -c "from app.quantities import *; print(render_quantity(120000,'L'), render_quantity(120000,'kL'), render_quantity(120000,'m³'))"
python3 -c "from app.quantities import *; print(render_ist('2026-10-07T11:10:00Z'), window_label('2026-10-08T00:10:00+05:30'))"
```

## Implementation — PR 36: Custody (dispatch, proof, rejection, waste)

[docs/pr-36.md](docs/pr-36.md) describes PRD §09's off-site transport row and
A17. The arithmetic of the acceptance replay was already right
(`site_balance = opening − Σ accepted`); what the row asks for is the custody
around it, so the six events of the PRD's table are now six different things. A
**proposed trip** reserves stock and moves nothing until
`POST /v1/consignments/{id}/dispatch` moves it once (`ALREADY_DISPATCHED` on a
second attempt); a gate out carries its challan, vehicle, custodian and
destination, and may not exceed the stock (`OVER_DISPATCH`). A **receipt** is the
receiver's record — who received it, when the gate saw it, what exceptions were
written on it, and the receiver's own document reference — and only that
reference **proves** the acceptance, so a gate pass alone leaves the trip open
with `DESTINATION_PROOF_MISSING` until
`POST /v1/consignments/{id}/destination-proofs` supplies it. A **rejection**
earns no destination credit and keeps its custody until
`POST /v1/consignments/{id}/rejection-dispositions` says where the material went;
a **return** stays inside the site balance rather than being added to it. The
reconciliation now carries a **custody ledger** that places every litre — at
source, in transit, accepted at destination, unproven, returned, rejected
awaiting disposition, reused internally — and names the unresolved remainder
`unexplained` instead of absorbing it. **Waste documents** are typed, normalised
onto a catalogue, bound to the competence determination that placed the movement
in the regime, always `enters_volume_identity: false`, and a challan is not a
manifest. Closure reads the same ledger, so `DESTINATION_PROOF_MISSING`,
`REJECTION_AWAITING_DISPOSITION` and `WASTE_RECORDS_MISSING` are blockers there
too ([docs/pr-36.md](docs/pr-36.md), ADR 50).

```bash
python3 -m app.transport replay       # the A17 trip from zero: 700 L, unexplained 0, closes yes
python3 -m app.transport reconcile    # the seeded pilot's custody ledger and trips
```

## Implementation — PR 37: Lab scope, recognition, and records that are not handovers

[docs/pr-37.md](docs/pr-37.md) describes PRD §13/§09's laboratory row and A18.
Three questions that look like one are answered separately from different bodies
of facts. **Scope**: does a verified certificate cover the reported matrix?
**Recognition**: was the *laboratory* recognised for that matrix on the date the
sample was analysed — answered by a register the platform holds
(`laboratories` + `laboratory_recognitions`, withdrawable by an independent
officer), not by the certificate's letterhead. **Record kind**: for a statutory
requirement, is there a record under a named provision
(`official_references` with `statutory_basis`, issuer, reference and exceptions)?
A contractual custody chain is stored as exactly that and refused as
`CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD`, never folded in. All three are
checked at the **sampling or test date** (`sampled_at`/`tested_at`, with
`as_of_basis` reported), not at the date the paperwork moved. Verification is
independent: `403 VERIFIER_MUST_DIFFER` when the verifier recorded the report or
the certificate. A valid certificate whose scope excludes the matrix leaves the
report preserved (`original_bytes_retained`, digest, result text, failed
attestation) and the mandatory test failing with `LAB_SCOPE_NOT_ESTABLISHED`.
Documented **deficiencies** are their own rows with a code catalogue: they block
reliance while open and stay in the history after they are resolved
([docs/pr-37.md](docs/pr-37.md), ADR 51).

```bash
python3 -m app.evidence a18                 # the acceptance replay: out of scope, preserved, refused
python3 -m app.evidence verdict CERT-… --evidence EVD-… --matrix WASTEWATER --as-of 2026-10-07T11:10:00Z
```

## Implementation — PR 38: four kinds of artefact and a support inventory that is not a certificate

[docs/pr-38.md](docs/pr-38.md) covers PRD §10's electronic-evidence package and
A19. Native signed evidence, provider proof, regulator-issued documents and party
attestations are four kinds with four trust paths: a party can only attest for
itself, and a contractor importing an authority's order is its **recorder**, never
its issuer — naming its own organisation is refused (`RECORDER_CANNOT_BE_ISSUER`)
and the attempt is **kept** in `artefact_refusals` so the inventory can list it.
Verification is independent (`VERIFIER_MUST_DIFFER`), so "may not verify" and
"must not verify your own work" stay different answers. **Keys rotate**
(`POST /v1/signing-keys/rotate`, with a required basis, recorded generations, and
retirement kept as a validity window rather than a revocation): re-exporting the
same committed sequence after a rotation reproduces the signed content digest
exactly and differs only in the signature, while the earlier package still
verifies under its archived key. **Source-device facts** are stored per field with
a declared source, so absent (`NOT_SUPPLIED`), unsourced (`NO_DECLARED_SOURCE`)
and unstructured (`UNSTRUCTURED_DECLARATION`) stay unknown with a reason and are
never inferred. The **section 63 support inventory** follows the PRD's four
components (origin, production, integrity, certificate support) with each
limitation beside the facts it limits, states `certification.claimed: false` and
`execution_status: NOT_EXECUTED`, and travels inside the export as signed content
([docs/pr-38.md](docs/pr-38.md), ADR 52).

```bash
python3 -m app.native_evidence a19           # import, refusal, rotation, unknown device facts
python3 -m app.native_evidence inventory --revision REV-… --json
python3 -m app.native_evidence keys          # generations and retirement windows, never secrets
```

## Repository contents

Markdown planning documents, the PR 1 Python implementation under `app/` with tests under `tests/`, and PR documentation under `docs/`. No open-source license is granted by this repository at this time.

This fork of [`Sehaan-1/batch-passport-india`](https://github.com/Sehaan-1/batch-passport-india)
carries the work through PR-40/A21. Upstream's `main` was re-pushed on
2026-12-27 with an earlier form of the same application; the reconciliation, the
evidence that the fork is a strict superset, and the procedure for repeating the
check are in [docs/upstream-sync.md](docs/upstream-sync.md). After the merge
upstream is an **ancestor** of this branch, so later syncs start from a shared
history instead of 37 conflicted files.
