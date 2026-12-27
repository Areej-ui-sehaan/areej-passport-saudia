# ADR 34 — Verifier handover, pinning and retirement (PR-25 amendment)

**Status:** accepted · implemented (535 tests) · **PR:** PR-25 (amendment:
`app/verifier_release.py`, `app/schema_pr25.py`, `app/http_pr25.py`) ·
**Amends:** ADR 30 · **See also:** ADR 29 (export package), ADR 31
(retention), ADR 33 (exit)

## Context and problem

ADR 30 established *what* the verifier decides. PRD §16 asks for more than a
decision procedure: it requires the verifier itself to be **deliverable** and
**keepable**:

> Publish a human-readable specification, a checksum-pinned verifier release,
> a signed example bundle and deliberately failed fixtures. Deliver a trust
> policy through an independent administrative channel. Test verification
> from an account without vendor access and with the network disabled. […]
> Keep the verifier for each supported archive profile available through the
> longest binding retention period. Before retiring a profile, test
> verification against the preserved original and document any migration
> attestation.

Read literally, those are unverifiable claims unless the system stores the
facts. "We published a pinned verifier" means nothing if the pin can be
re-pointed later; "we have deliberately failed fixtures" means nothing if
nobody knows which failure each fixture is supposed to produce; "the verifier
stays available through retention" means nothing if a release can be retired
while it is the only one that can read an archive.

The fourth gap is subtler. ADR 30 said the trust policy is supplied out of
band, but resolved it against *the policy as it is now*. PRD §16 says "resolve
trust at the stated signing time". A key rotation — or a revocation, which
happens precisely when a key is compromised — would otherwise make every
package signed before the change either untrusted (rotation) or trusted
(revocation), both wrong.

## Decision

1. **A release is pinned once, never re-pointed.** `register_release` records
   the windows of archive profiles a verifier version supports.
   `publish_kit` computes the kit's checksum listing, writes it as the
   release's `artefact_digest`, and refuses (`RELEASE_PIN_CONFLICT`) if the
   pin already exists and the bytes differ. The pin covers the pinned
   verifier sources byte for byte, so "the release equals these bytes" is a
   stored equality, not a promise.
2. **The kit is runnable, and it proves itself.** The published kit contains
   `SPEC.md`, `RUN.md`, `checksums.json`, `run_verify.py`, the pinned
   `verifier/` package (standard library only), a signed example bundle with
   the sample trust policy that verifies it, and one fixture directory per
   deliberately failed case. `run_verify.py --self-check` re-computes the
   checksums, verifies the example and reproduces each failed case from the
   example, failing if any outcome differs from its documentation. The same
   check runs in-process before publication, so a kit that documents the
   wrong failure cannot be published.
3. **The four A08 observations are mandatory, the freshness case optional.**
   A kit must demonstrate `FAILED_INTEGRITY` (byte changed), `INCOMPLETE`
   (attachment removed), `INDETERMINATE_TRUST` (timestamp chain omitted and
   trust policy withheld) — the three §10 probes plus the A08 substitution —
   and may add `HISTORICAL_ONLY`. The unavailable-trust case needs no byte
   change at all: withholding the policy *is* "a root supplied only by the
   archive".
4. **Independence is an attested origin, checked for laundering.** The
   compatibility report requires an `INDEPENDENT` fixture for every supported
   archive profile. Re-registering the same bytes as independent returns the
   original `SELF` row rather than overwriting the claim, so a self-produced
   fixture cannot be relabelled. The report presents independence as a claim
   with a named producer, not as something the application can prove.
5. **Trust resolves at the stated signing instant.** Policy entries may carry
   `valid_from`, `valid_to` and `revoked_at`. `_resolve_trust` selects the
   entry whose window contains `proof/index-signature.json.signed_at` (and
   `timestamped_at` for the TSA), reports `SIGNER_KEY_NOT_VALID_AT_SIGNING_TIME`
   / `SIGNER_KEY_REVOKED_BEFORE_SIGNING` / `SIGNING_TIME_UNKNOWN` as explicit
   unknowns, and treats revocation *after* signing as still-valid evidence —
   that is the whole point of archiving it. A timestamp that precedes the
   stated signing instant is an internal contradiction
   (`TIMESTAMP_BEFORE_SIGNING`, `FAILED_INTEGRITY`).
6. **Retirement is a tested migration.** A release cannot be retired without
   (a) a supported successor for the same format version, (b) an attestation
   reference, and (c) at least one preserved original that still verifies
   under the successor with an allowed outcome (`VERIFIED_WITHIN_SCOPE`,
   `LIMITED_BY_SCOPE`, `HISTORICAL_ONLY`, `INDETERMINATE_TRUST`). A damaged
   preserved original is `PRESERVED_ORIGINAL_UNVERIFIABLE` and blocks the
   retirement. The retirement, its attestation and the test outcomes are
   journalled.
7. **Coverage is reported against binding obligations.** `verifier-coverage`
   states, per supported profile, whether a supported release exists, the
   longest binding retention due date in the project, and whether a
   preservation hold makes retention unbounded — which is exactly why a
   release may never be retired into an empty successor set.

## Consequences

- A recipient can keep the kit, run it offline on a clean account, and see
  the example verify and the three failures fail *for different reasons* —
  the PRD's distinguishing requirement, demonstrated by the shipped
  artefact rather than by a test in this repository.
- The pin makes the release auditable: a kit that does not match the pin is
  detectable by the recipient and refused by republication.
- Trust survives rotation and revocation: archived packages keep verifying
  under the key that was valid when they were signed, and a revocation after
  signing does not retroactively invalidate the evidence (it is reported, and
  the policy can still withhold the entry entirely).
- Retention and verifier availability are now expressed in the same units
  (binding periods), so "we kept the verifier long enough" is a query, not a
  statement.
- The pilot's pin is a SHA-256 over a canonical listing of the kit files.
  Production will additionally sign the release record with the same
  detached-signature profile used for packages; nothing in the design depends
  on the pin being unsigned, only on it being immutable.
