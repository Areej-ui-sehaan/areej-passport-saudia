# ADR 21 — Decision reliance integrity (PR-16)

**Status:** accepted · **PR:** PR-16 (audit of the PR-3 decision slice,
`app/signing.py` decisions) · **Amends:** ADR 06, ADR 15

## Context and problem

PRD §07 PR-16: *"Record receipt, request changes, refusal,
utility-directed treatment and retest, diversion or externally issued
authorisation as distinct intents. Capture issuer, reference,
effective window, point, quantity basis and conditions as applicable."*
Observable acceptance: *"A utility receipt cannot appear as
authorisation. A conditional decision with an unmet prerequisite
remains blocked even if both people have signed."*

The PR-3 slice already separates intents (`is_authorisation` only for
`EXTERNAL_AUTHORISATION`), refuses recorder-as-issuer, blocks reliance
on unmet conditions, and (ADR 15) flags decisions whose evidence is
superseded. A 16-scenario probe found the reliance path is still
porous:

- **Expired and not-yet-effective authorisations rely.** Reliance
  ignores `effective_from`/`effective_to` entirely: an
  `EXTERNAL_AUTHORISATION` whose window ended in 2020 becomes
  `verified_external_authorisation` after verification; so does one
  starting in 2099. Inverted windows are accepted.
- **Issuer identity is unverified free text:** ghost organisations,
  ghost issuer persons, and issuer persons who do not belong to the
  issuer organisation are all stored as fact.
- **Packet linkage is unverified:** a ghost or cross-revision
  `submission_id` is accepted, so a decision can claim to bind a
  packet it does not.
- **Conditions are malformed-tolerant and frozen:** non-list garbage
  crashes with `AttributeError` (500-class), blank/duplicate codes
  pass, and — because `met` is only recorder-asserted at record time
  with no fulfilment path — an initially unmet condition blocks
  reliance *forever*, even when the prerequisite is later satisfied.
- **Self-verification by the issuer:** the issuer person may verify
  their own issuance (only recorder ≠ verifier is enforced).
- **Duplicate external references** for the same revision mint
  duplicate authorisations; decision history within a second lists
  in random (id) order.

## Decision

1. **Issuer resolution.** `issuer_org_id` must exist
   (`ISSUER_ORG_UNKNOWN`); a supplied `issuer_person_id` must be an
   active person with an active membership in the issuer organisation
   (`ISSUER_PERSON_UNRESOLVED` / `ISSUER_PERSON_ORG_MISMATCH`) — the
   PR-05/PR-14 person-resolution pattern. Applies to all intents.
2. **Submission linkage coherence.** A supplied `submission_id` must
   exist (concealed 404) and belong to the decision's revision
   (`SUBMISSION_REVISION_MISMATCH`). When omitted and the revision is
   sealed, the sealed submission is auto-linked, so decisions bind the
   packet whenever one exists. Recording against an unsealed revision
   remains allowed (see Alternatives).
3. **Window-aware reliance.** Effective bounds are compared as
   instants (date bounds are whole days: `from` at 00:00, `to`
   exclusive at next midnight); `from >= to` refuses
   (`EFFECTIVE_WINDOW_INVALID`). Reliance precedence for external
   authorisations: **expired window → `blocked_expired`** (at record
   and verify, regardless of conditions); unmet conditions →
   `blocked_conditions`; future window → reliance withheld
   (`pending_verification` even after verification — a later verify
   after the window opens completes it; it never upgrades on a
   timer); otherwise verified authorisation relies. ADR 15's flag
   protocol still overrides reliance while flagged.
4. **Verifier condition re-attestation.** `verify_decision` accepts an
   optional `conditions` list that must cover exactly the recorded
   codes (`CONDITIONS_MISMATCH` otherwise); the independent verifier
   thereby attests fulfilment, replacing the frozen recorder claim.
   Omitting it preserves current behaviour (unmet stays blocked —
   the acceptance pin).
5. **Verifier independence.** The verifier must differ from the
   recorder (existing) *and* from the issuer person
   (`VERIFIER_IS_ISSUER`).
6. **Conditions shape validation.** Conditions must be a list of
   `{code, description, met}` with stripped non-empty code/description
   and unique codes, else `CONDITIONS_INVALID` (no more
   `AttributeError` 500s).
7. **Duplicate external references** for the same revision return the
   existing decision with `duplicate: true` (the lost-response
   contract); the same reference on another revision is a distinct
   decision. Decision history is insertion-ordered (`rowid`).

## Alternatives considered

- **Sealed-only decision recording** (mirroring PR-15). Rejected:
  unlike signatures, decisions bind a revision, not a digest, and the
  ADR 15 evidence-flagging machinery is designed around pre-seal
  evidence/decision interplay (decisions recorded against drafts are
  flagged when their evidence is corrected). Linkage coherence plus
  auto-link gives packet binding whenever a packet exists, without
  breaking that design. (Blast radius confirmed: PR-10 fixtures record
  decisions pre-seal by construction.)
- **Allow the recorder to edit condition fulfilment.** Rejected: the
  recorder asserting their own conditions met is exactly the
  self-attestation the verifier exists to break. Fulfilment is
  attested by the independent verifier at verify time.
- **Drop window enforcement (status quo).** Rejected: probe 8/9 show
  expired/future authorisations reaching full reliance — the single
  most dangerous reliance defect in the slice.
- **Global uniqueness of `external_ref`.** Rejected: one regulatory
  letter legitimately covers many batches/revisions; duplication is
  only meaningless per (revision, reference).

## Consequences and failure modes

- Reliance vocabulary gains `blocked_expired`; consumers keying on
  `verified_external_authorisation` are unaffected (it is now
  strictly harder to reach).
- A decision recorded with unmet conditions now has a governed path
  to reliance (verifier re-attestation) instead of being permanently
  dead — while remaining blocked until that independent act.
- Decisions recorded pre-seal keep `submission_id: null` unless one
  is supplied (linkage then validated); sealing later does not
  retro-link them (recorded history is not rewritten).
- No schema change; no new routes (`verify_decision` gains an
  optional body field). `http_api.py` line count unchanged.
