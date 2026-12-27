# ADR 33 — Exit delivery, acceptance and post-closure verification (PR-28)

**Status:** accepted · implemented (535 tests) · **PR:** PR-28
(`app/exit_delivery.py`) · **See also:** ADR 30 (verifier), ADR 31
(retention), ADR 32 (disclosure), ADR 34 (verifier handover and pinning), ADR
38 (exit plan, verifier support window and custodian independence)

## Context and problem

PRD §10 PR-28 asks to deliver copies **and a verifier** to both approved
destinations, record acceptance, residual retention obligations, the successor
organisation and account deactivation. The acceptance test is:

> after the billed account closes, a designated utility custodian
> independently verifies the retained package.

The exit is the moment a records product usually fails: the vendor's account
is closed, the copy is a zip nobody can check, the recipient never formally
accepted it, and the retention obligations that survived the contract are
forgotten. Every one of those is a *record* problem, not a billing problem.

## Decision

1. **Two approved destinations, never one.** A delivery needs at least two
   distinct organisations drawn from the project's approved parties, must
   include a `UTILITY_CUSTODIAN`, and must include a `CONTRACTOR_RECORDS` or
   `SUCCESSOR` recipient (`DESTINATIONS_REQUIRED`,
   `DESTINATIONS_NOT_DISTINCT`, `UTILITY_CUSTODIAN_REQUIRED`,
   `CONTRACTOR_DESTINATION_REQUIRED`, `DESTINATION_NOT_APPROVED`).
2. **The verifier ships with the copy.** Each destination row records the
   package id, the signed `content_digest` and the verifier reference
   (`bp-verify/1.0`), so every holder can check its own copy without the
   vendor, offline, in the future.
3. **Acceptance is per destination and by that destination.** Only the
   receiving organisation may accept its own copy (`NOT_A_DESTINATION`), the
   acceptance reference is required (`MISSING_BASIS`), and the delivery is
   `accepted` only when all destinations have accepted
   (`DELIVERY_NOT_ACCEPTED`).
4. **Residual obligations are snapshotted at delivery.** The obligations that
   still bind (retention classes per party) are frozen into the delivery row,
   so a later closure cannot be argued to have ended them.
5. **Deactivation closes the account, not the record.** Deactivation revokes
   the billed organisation's sessions and grants, records the deactivation
   reference and timestamp, writes `BILLED_ACCOUNT_CLOSED`, and leaves the
   case rows, evidence bytes and audit events untouched. Retrieval still works
   afterwards.
6. **The custodian verifies after closure, with external trust material.**
   `POST /exit-deliveries/{id}/verify` is available to the custodian (not the
   closed account), returns `account_closed`, the destination the check was
   performed from, and the verifier verdict. Without an independently
   supplied trust policy the honest answer is `INDETERMINATE_TRUST`, never
   `VERIFIED`. Results are persisted (`RETAINED_PACKAGE_VERIFIED`).

## Consequences

- Exit is evidenced, not announced: two accepted copies, a verifier each, a
  frozen obligation snapshot and a dated closure.
- The utility can prove the retained package still verifies years later with
  the vendor gone, which is what "retain evidence" has to mean in practice.
- Because deactivation revokes grants but keeps rows, the departing
  organisation cannot re-enter, while the receiving custodian can still read
  and verify — the asymmetry is the point.
- The pilot uses HMAC-based pilot keys. Production would substitute real
  asymmetric signer and TSA roots; nothing in the delivery or verification
  design depends on the algorithm, only on the trust policy being supplied
  out of band.
