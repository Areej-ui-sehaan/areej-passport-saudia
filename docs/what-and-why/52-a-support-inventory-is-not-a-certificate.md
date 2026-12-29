# 52 — A support inventory is not a certificate, and rotation is not re-signing

**Decision.** The platform assembles the facts a section-63 certificate *needs*
and refuses to be the thing that supplies the certificate. Three mechanisms had
to be built for that refusal to be real rather than a disclaimer:

1. **Four artefact kinds stay four kinds.** A native signed document (its own
   container), a provider proof (a transaction receipt), a regulator-issued
   document (an authority's own paper) and a party attestation (one party's
   statement about itself) are separate rows with separate trust paths. A party
   can only attest for itself; a contractor importing an authority's order is
   its **recorder**, never its issuer, and naming its own organisation as issuer
   is refused **and recorded**, so the attempt is visible in the inventory.
2. **Keys rotate; signatures do not move.** Retiring a key stops it signing new
   bytes and leaves every signature it made verifiable under the archived
   material. Re-exporting the same committed sequence after a rotation
   reproduces the signed content digest exactly and differs only in the
   signature — which required excluding packaging-time material from the signed
   content (the double projection bug in `readable/inventory.md` was in the way).
3. **Unknown stays unknown.** A source-device fact is stored per field with its
   own state and its declared source. Absent, undeclared and unstructured are
   three different reasons for "unknown", and none of them is filled in later.

**Why.** A19 is written to catch three specific confusions. "Import an external
order using a contractor account" — the platform must be able to hold the
authority's document without pretending the platform or the contractor issued it.
"Verify that the recorder cannot become the issuer" — if the rule is only an
exception, the attempt vanishes; a reviewer can't see who tried to launder a
document through their own account. "Re-export after key rotation" — if a
rotation changes the signed content hash, either every earlier export looks
tampered with, or the platform is told to re-sign, which replaces evidence with a
new assertion. "Missing source-device facts remain unknown" — the temptation is a
default, and a default device fact is a fiction in an evidentiary package.

The section-63 discipline (Bharatiya Sakshya Adhiniyam 2023, s.63 and the
Schedule) is: preserve the facts, keep the worksheet visibly separate from the
executed certificate, and never sign on a missing party's behalf. The PRD states
the limitations per component — a screenshot does not establish the originating
system's operation; a contractor cannot attest to a laboratory's internal system;
each derivative has an independent digest; never prefill a declaration of truth.
Those sentences are the deliverable, not the artefacts alone: the inventory
carries each one beside the facts it limits.

**Alternatives considered.**

1. *One `evidence_files.kind` flag.* Rejected in ADR 07 and rejected again here:
   the four objects have different authors, different trust roots and different
   limits, and A19 fails the moment one can stand in for another.
2. *Re-sign after rotation so every export verifies under the current key.*
   Rejected: a re-signature is a new assertion about old facts. The archive must
   let a reader verify what was signed *then*; retirement is a window end
   (`valid_to`), not a repudiation (`revoked_at`).
3. *Keep the signer evidence inside the signed content.* Rejected on the same
   ground: it names the key that made the signature, so a rotation would change
   the content it signs. Signature, timestamp and signer evidence are packaging
   and trust material; each export's `index.json` still lists them, and PR-25's
   verifier resolves them out of band.
4. *Default unknown device facts to the recorder's client.* Rejected outright.
   The platform does not know, and a plausible value is worse than a blank one.
5. *A "certified" boolean on the inventory.* Rejected: the field would be set by
   someone who is not the court. The inventory states `certification.claimed =
   false`, `executed_statutory_certificate = false` and why, and lists per item
   what is verified and what remains unknown.

**What was built.**

* `signer_keys` rebuilt without `UNIQUE(org_id, purpose)` (`generation`,
  `rotated_from`, `valid_to`, `retired_at`, `rotation_basis_ref`) plus
  `key_rotations`; `rotate_signing_key` refuses without a basis, refuses another
  organisation's key, and refuses to improvise when no active key exists
  (`SIGNING_KEY_RETIRED`). `signing_key_history` lists generations — never
  secrets — and `key_material` reports retirement as a validity window.
* `artefact_refusals`: every `RECORDER_CANNOT_BE_ISSUER` and
  `ATTESTATION_FOR_OTHER_PARTY` attempt is stored with the org that was named,
  so the inventory can list `refused_attempts`. Verification re-checks the rule
  for rows written before it existed.
* `signed_artefacts` gains per-field `device_facts_json` (+ `device_facts_source`,
  `issuer_identity_source`, `received_via`, `received_at`, `recorder_role`,
  `order_ref`, `order_issued_at`). `import_external_order` requires the
  authority's reference and the channel it arrived by.
* `section63_inventory` follows the PRD's four components with their
  limitations, groups party attestations by attesting organisation, lists unknown
  device facts and refused attempts, refuses certification in words, and carries
  a stable `inventory_digest` over the artefacts and refusals only.
* The export package carries `proof/section63-support-inventory.json` and
  `readable/section63-support.md` as **signed content**, built at the committed
  cutoff — so two exports of one sequence (before and after a rotation) hash the
  same, and the support inventory is covered by the package digest rather than
  asserted beside it. Key history is a current view and is deliberately omitted
  from a cutoff export (the signing key is in `proof/signer-evidence.json`).

**Consequences.** A19's four clauses are now observable rather than argued:
the recorder/issuer pair is stored and re-checked, the refusal is kept, the
re-export reproduces the same signed content under a new signature with the old
package still verifying, and an unknown device fact appears in the inventory as
unknown with the reason it is unknown. The cost is that a stolen key cannot be
"replaced" silently — a rotation is a recorded act with a named basis, and an
organisation that retires everything without issuing a successor cannot sign
until it says why.
