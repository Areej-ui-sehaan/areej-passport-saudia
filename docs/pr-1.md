# PR 1 — Identity & authority scope (first engineering iteration)

**Requirement IDs:** PR-01 – PR-04, PR-33, PR-34 · **Acceptance:** A01, A14, A15 ·
**Delivery-plan iteration:** §12 Iteration 3 (identity, gated on the G1 fixture) ·
**Workflows:** Weeks 5–8 core build, identity slice

> Interpretation: there was no open GitHub PR #1 in this repository. PR 1 here is
> the first code iteration in the delivery plan's engineering sequence — the
> identity/authority slice that every later iteration (cases, evidence, signing,
> stops, exports) depends on. It builds on the fictional two-organisation
> Maharashtra fixture (Iteration 1–2 redacted-case classification is represented
> by the seeded `IN-MH-TTC-DEMO` fixture; real partner validation remains a G1
> business activity, not a software claim).

## What this PR builds

A dependency-free Python 3.11 application (standard library only: `http.server`
+ SQLite) implementing a modular-monolith slice per Delivery Plan §09:

| Module | Responsibility |
| --- | --- |
| `app/auth.py` | Organisations, persons, invitations, sessions, scoped grants, authorisation rechecks (PR-01, PR-02) |
| `app/projects.py` | Project party map and readiness blockers (PR-03) |
| `app/authority.py` | Immutable authority-profile versions, assets, instruments, scope findings, evidence docs, route-obligation evaluator (PR-04, PR-33, PR-34) |
| `app/db.py` | SQLite schema (PRD §13 relations for this slice), append-only hash-chained audit journal (PRD §14), idempotency store |
| `app/http_api.py` | `/v1` contract subset (PRD §17), stable error bodies, concealed 404, dev-mode session mint |
| `app/static/index.html` | Single-page demo UI (no build step) |
| `app/seed.py` | Fictional TTC demo fixture: EPC contractor, developer, utility/CETP operator, statutory issuer; six demo people; site P-2; documents O-1/N-2; baseline assessment = `REVIEW_REQUIRED` |

### Behaviour highlights

- **Invitations (PR-01):** single-use, expiring, stored only as hashes, bound to
  the invited email. A forwarded link presented by anyone else fails with
  `INVITE_RECIPIENT_MISMATCH`, creates no account/session, and does not consume
  the invitation. The status probe reveals no organisation case data.
- **Explicit acting organisation (PR-01/PR-02):** every session names one acting
  organisation; sensitive roles (`org_admin`, signatory, decision officer,
  records officer, project admin) require MFA-verified sessions.
- **Scoped grants (PR-02):** organisation + project + role + actions + validity
  window + issuer + delegation evidence. Rechecked on every commit — revoking a
  delegate after a preview fails the next write and removes visibility
  (search/export included) without creating a decision event or erasing history.
- **Concealed denial (A01):** missing and foreign resources return byte-identical
  404 bodies (modulo correlation id); search filters by membership *before*
  counts, so invisible records contribute neither rows nor counts.
- **Party map (PR-03):** owner, account holder, EPC/MEP, preparer, occupier,
  consent holder, EHS lead, network controller, destination operator and
  statutory issuer are independent. Unresolved roles are allowed in draft;
  `GET /v1/projects/{id}/readiness` names every `UNRESOLVED_ROLE` /
  `MISSING_REQUIRED_DELEGATION` blocker. A billing contact never satisfies the
  consent-holder role.
- **Sealed site profiles (PR-04):** changing the receiving point (or crossing an
  instrument/profile expiry) creates a new immutable version, preserves the old
  one, and clears eligibility to `pending_review`. Assessments are stored per
  version and never rewritten.
- **Instrument scope (PR-33/A14):** scope is phase + point + stream, with fixed vs
  continuing validity distinguished. A blank expiry never passes; an old printed
  date is cured only by a reviewer's *documented determination* — a generic
  continuing-validity rule document explicitly does not cure it.
- **Route obligations (PR-34/A15):** site, network and destination are evaluated
  independently, supporting standing basis / event-specific decision / verified
  inapplicability as distinct modes. CETP membership, a connection record and a
  domestic-STP order without industrial-stream scope keep the result
  `REVIEW_REQUIRED` with precise reasons; a verified prohibition forces `HELD`
  and outranks every positive reply while preserving all other reasons.
  `REQUIREMENTS_RECORDED` means "no blocker on the recorded evidence" — it is
  **not** a discharge permission, consent, or filing.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| PR-01 Identity | `auth.create/accept/revoke_invitation`, `verify_organisation`, MFA gate | `test_identity.TestInvitations`, HTTP forwarded-invite test |
| PR-02 Access | `auth.issue/revoke_grant`, `active_grant`, `check_action` recheck, `visible_projects` | `test_identity.TestGrants`, HTTP revoke/search tests |
| PR-03 Project | `projects` party map + `readiness` | `test_authority.TestProjectParties` |
| PR-04 Site | `authority` profiles/versions/assets + derived `eligibility_for` | `test_authority.TestProfileVersions` |
| PR-33 Instrument scope | `_validity_ok`, scope matching (A14) | `TestInstrumentValidityA14` |
| PR-34 Route obligations | `authority.evaluate` (A15) | `TestScopeEvaluation` |
| A01 negative access | concealed 404 equality, search/export denial, idempotency | `test_http_api.TestContract` |
| §17 error contract | `app/errors.py`, correlation ids, `no-store` | HTTP error-shape test |
| §14 audit journal | hash-chained `audit_events`, `verify_chain` | identity tests assert chain + history retention |

Run the suite (31 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
```

## Run the demo

```bash
BATCH_PASSPORT_DEV_MODE=1 python3 -m app          # http://127.0.0.1:8000 (PORT overridable)
```

1. Sign in as *Rohan (utility reviewer)* — the party map shows the unresolved
   EHS lead and the consent holder's missing delegation.
2. **Run assessment** — `REVIEW_REQUIRED`: membership ≠ stream acceptance,
   connection ≠ stream scope, domestic STP ≠ industrial scope.
3. **Record O-2 …** (as Meera, decision officer) then re-run — site/network
   `RECORDED_BASIS`, destination `STANDING_BASIS`, overall
   `REQUIREMENTS_RECORDED` (evidence assessment only, not permission).
4. **Add verified prohibition** — overall becomes `HELD`, reasons preserved.
5. **Simulate receiving-point change** — new sealed version, eligibility cleared
   to `pending_review`, previous version preserved.

API examples (dev mode, fictional identities):

```bash
TOKEN=$(curl -s -X POST localhost:8000/v1/dev/sessions -H 'Content-Type: application/json' \
  -d '{"person_id":"PER-ROHAN-DEMO","acting_org_id":"ORG-UTIL-DEMO","mfa_verified":false}' | \
  python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s localhost:8000/v1/search?q=TTC -H "Authorization: Bearer $TOKEN"
```

## Deliberately out of scope (later PRs / iterations)

Cases, batches and revisions (PR-05–08, Iteration 4); custody/lab evidence
(PR-09/10); policy engine and submission (PR-11–13); signing/countersignature
(PR-14–19, Iterations 5–6); actuals/closeout (PR-20–23); export/verifier,
retention clocks (PR-24–28, PR-39, Iteration 7); accessibility/load/ops
(PR-29–32, Iteration 8); quantities/units (PR-35) and transport/lab checks
(PR-36/37).

## Known limitations of this slice (honest list)

- **Dev-mode sessions** (`BATCH_PASSPORT_DEV_MODE=1`) mint demo sessions without
  an identity provider and are refused otherwise. Production must use the bought
  IdP per Delivery Plan §10; sessions here model the context it supplies.
- **Bootstrap organisation creation** is unauthenticated and yields
  `pending_verification`; email squatting is mitigated only by invitation-email
  binding. Replace with verified onboarding before any real tenant exists.
- **Single-node SQLite** pilot store; no pagination cursors, rate limiting, or
  background workers yet. Idempotent-replay races under true concurrency are
  bounded by the unique key but not fully serialised.
- The audit journal is hash-chained but not yet independently witnessed —
  external checkpoints arrive with the signing/export iteration (§15/§16).
- No quantity arithmetic yet (PR-35), so no unit-conversion behaviour is claimed.
