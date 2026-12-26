# ADR 07 — Native signed evidence vs proof vs attestation (PR-38)

**Context.** PR-38/A19: keep native signed evidence, provider proof,
regulator-issued documents, recorder identity and party-specific attestations
distinct; import an external order with a contractor account and prove the
recorder cannot become the issuer; re-export after key rotation without
replacing earlier proofs; missing source-device facts stay unknown. Produce a
section-63 *support inventory* without claiming certification.

**Alternatives considered.**
1. *One `evidence_files` kind flag.* Rejected: conflating a provider receipt
   with the regulator's document, or an internal attestation with a native
   signature, is exactly the A19 failure. They are different objects with
   different trust paths.
2. *Re-signing/importing bytes into platform proofs.* Rejected (§15): an
   internal countersignature binds the dossier; it must never appear as a
   regulator order, and re-export must not replace earlier signatures.

**Decision.** New `signed_artefacts` relation with `artefact_kind ∈
{NATIVE_SIGNED_DOCUMENT, PROVIDER_PROOF, REGULATOR_ISSUED_DOCUMENT,
PARTY_ATTESTATION}`:
- External kinds require `issuer_org_id ≠ recorder org`; a contractor importing
  a regulator order is stored as recorder, never issuer
  (`RECORDER_CANNOT_BE_ISSUER`). Party attestations invert the rule: you can
  only attest for your own organisation.
- Verification is a separate act by a different authorised person
  (`pending → verified`), preserving certificate-chain digest, provider
  reference, validation time/status as reported facts.
- `device_facts` defaults to `unknown` and is never inferred.
- `section63_inventory()` is a read-only projection listing every artefact,
  signature/refusal, external decision ref and recorder/issuer pair with an
  explicit non-certification disclaimer; re-running it (e.g. after key
  rotation) yields identical artefact ids/digests — it mints no new proofs.

**Consequences.** Iteration 7's verifier/export can consume these distinctions
directly; A19's recorder/issuer and re-export properties hold at the data
model level, not by convention.
