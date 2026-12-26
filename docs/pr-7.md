# PR 7 — Declaration audit (PR-07)

**Requirement IDs:** PR-07 · **Acceptance:** PRD §04 PR-07 row ("an unknown
component remains visible; a restricted disclosure cannot satisfy a required
check when the authorised reviewer lacks access"), §04 field contract
(`declaration.entries`, `declaration.restricted_refs`) · **Delivery-plan
iteration:** §12 Iteration 4 ("case identity") — audit pass over the
declaration slice first delivered in PR 2 ·
**Planning:** [`docs/what-and-why/02-batch-model.md`](what-and-why/02-batch-model.md)
(as amended), [`12-declaration-completeness-and-restricted-access.md`](what-and-why/12-declaration-completeness-and-restricted-access.md)

> Scope guard: PR-07 was nominally implemented in PR 2
> (`cases.add_declaration` / `declaration_completeness`). This iteration
> audits that slice against the PRD wording. Sealing/signing/policy
> machinery is touched only where declaration completeness feeds it
> (`DECLARATIONS_COMPLETE`); no new signing behaviour is added.

## What this PR builds

| Module | Responsibility |
| --- | --- |
| `app/declarations.py` (new, extracted from `cases.py` to respect the 1,000-line ceiling; re-exported via `cases`) | Revision-level completeness assertion (`set_declaration_assertion`: `none`/`complete`); capture coherence in `add_declaration` (restricted⇔reference, disclosed⇔assertion, duplicate refusal, stripped text, validated unit); `declaration_completeness` with assertion/legacy blockers and entry count; `actor_can_access_restricted` server-side grant derivation |
| `app/schema_pr07.py` + `app/db.py` | `batch_declaration_assertions` table (CREATE TABLE IF NOT EXISTS) |
| `app/auth.py` + `app/seed.py` | New `restricted_disclosure_access` action for `utility_reviewer`, `utility_decision_officer`, `records_officer` (role maps + seed grants); seeded B-047 gains its disclosed supplier-document declaration (PRD §20 08:00) |
| `app/policies.py` | `run_checks` derives restricted access from the actor when not explicitly supplied by trusted in-process callers; contractor-checklist view records restricted entries, utility/both fails closed; assertion joins the check input digest |
| `app/http_api.py` + `app/http_pr07.py` | `POST /v1/revisions/{id}/declaration-assertion`; completeness and checks endpoints derive access server-side and ignore client flags; `/health` release → `pr-7` |
| `tests/test_pr07_declaration.py`, `tests/test_http_pr7.py` | 14 new tests (175 total); three sealing fixtures now record an explicit `none` |

### Defects found by the audit (each covered by a failing-first test)

1. **Empty declaration list passed silently** (`complete=true` with zero
   entries). Contract: an empty list needs an explicit declaration of
   none. Packets that sealed on the implicit-empty defect now block with
   `MISSING_DECLARATION_ASSERTION` until asserted.
2. **Restricted access was client-asserted.** Both HTTP endpoints honoured
   `reviewer_can_access_restricted` from query/body — anyone could flip a
   restricted disclosure to "satisfied". Access is now derived from the
   actor's grants (`restricted_disclosure_access` action); client flags
   are ignored entirely.
3. **Incoherent statuses passed checks.** `status=restricted` with no
   reference and `status=disclosed` with no assertion both satisfied
   completeness vacuously. Capture now refuses them, and legacy rows
   surface as `RESTRICTED_DISCLOSURE_UNREFERENCED` /
   `DISCLOSURE_ASSERTION_MISSING` blockers.
4. **Duplicate entries accepted**, including case/whitespace variants.
   Identical (additive, product, supplier) on one revision is refused
   (`DUPLICATE_DECLARATION`); the same additive under a different product
   remains allowed.
5. Text fields stored unstripped; garbage `unit` stored when no amount was
   given. Both normalised/validated now. (Amount grammar — kg, negative
   and rate amounts refused, bare-number + unit normalised to litres —
   was sound and is unchanged.)

### Behaviour highlights

- **Unknown stays visible and blocks** (`UNKNOWN_COMPONENT`), in
  completeness, in the sealed manifest, and in revision reads.
- **Restricted disclosures** satisfy a required check only for an actor
  holding server-derived access (authorised reviewers/records roles with
  live grants, MFA-gated by their sensitive roles). The contractor seal
  path records the referenced disclosure as declared — with that rationale
  preserved in the check run — while utility-side evaluation fails closed
  without access. A restricted packet therefore seals *to* a reviewer but
  can never be waved through *by* an unauthorised caller.
- **Assertion lifecycle:** `none` with entries present is
  `DECLARATION_ASSERTION_CONTRADICTED`; re-asserting `complete` resolves
  it. Assertions are journalled, immutable once sealed
  (`REVISION_SEALED`), and feed the check-run input digest.

## Traceability

| Requirement | Implementation | Automated evidence |
| --- | --- | --- |
| Capture additive/product/supplier/SDS/amount/source/assertion | `cases.add_declaration` | `TestCaptureCoherence`, legacy `TestDeclarations` |
| Unknown component remains visible & blocks | `declaration_completeness` | legacy `TestDeclarations.test_unknown_component_visible_and_blocks` |
| Restricted cannot satisfy check without reviewer access | `actor_can_access_restricted`, policies gate, HTTP derivation | `TestServerDerivedRestrictedAccess`, HTTP flag tests |
| Empty list needs explicit none | `set_declaration_assertion`, completeness blockers | `TestNoneAssertion`, seal-blocked test |
| Sealed predecessor/declaration immutability | `require_unsealed` on assertion + entries | `TestSealingWithDeclarations` |

Run the suite (175 tests, no dependencies):

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile app/*.py tests/*.py    # syntax gate (no linter is vendored)
```

Release marker: `/health` → `pr-7`.

## Known limitations of this slice (honest list)

- **Contractor-checklist satisfaction is a recording view, not reviewer
  reliance.** A utility actor deliberately running the contractor
  checklist sees the same recorded view; reliance must use utility/both
  evaluation. The stored run records checklist and actor for audit.
- **In-process callers of `policies.run_checks` can still pass an explicit
  boolean** (trusted code path, used by no HTTP route any more). Removing
  the parameter entirely is a future API cleanup.
- **Restricted content itself lives outside this slice** (evidence
  artefacts); here `restricted_ref` gates check satisfaction and is
  visible in the manifest as a reference, per the field contract.
- **Legacy incoherent rows**, if any exist in a deployed database, now
  block completeness rather than being rewritten — history stays as
  recorded; preparers correct them with successor revisions.
- Amount `0` on a declared entry is still storable (trace/no-effect
  declarations are a preparer assertion); no PRD rule forbids it here.
