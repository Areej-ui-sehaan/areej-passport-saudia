# ADR 06 — Submission packet, sealing, signing challenges, decisions (PR-13→PR-16)

**Context.** PR-13: show the final packet (files, declared omissions,
unresolved advisories, exact attestation, destination), seal one revision,
record dispatch, and track official receipt separately from reviewer receipt
and delivery. PR-14: assigned review with item-level questions distinguishing
missing evidence from substantive objections. PR-15: reauthentication,
presented scope, single-use challenge bound to exact bytes, delegation
evidence, explicit refusal; a second-tab edit after preview must fail stale.
PR-16: receipt / request-changes / refusal / treatment-retest / diversion /
external-authorisation are distinct intents; a receipt is never an
authorisation, and unmet conditions block reliance even when signed.

**Alternatives considered.**
1. *Sign-then-seal with server-side mutable manifest.* Rejected: byte-exact
   binding is the point (PRD §15). The manifest is canonical JSON (RFC 8785
   subset already used for audit digests), sorted by artefact id, quantities
   as decimal strings.
2. *Typed-name “signature”.* Rejected explicitly by §15 (“Never downgrade a
   required signature to a typed name”). Pilot proof is a provider-proof
   reference + digest returned against a one-use challenge; production binds
   a managed JWS/DSC/eSign provider behind the same challenge contract.
3. *One generic decision status field.* Rejected: receipt-as-authorisation is
   the central conflation bug (A19 family); intent is a typed enum carried
   end-to-end.

**Decision.**
- **Packet/seal (PR-13):** `build_packet` is read-only; `seal_revision`
  recomputes checks (`SUBMISSION` stage must pass under the currently active
  policy), freezes `manifest_digest` + `sealed_at`, and is idempotent — a
  retry after a lost response returns the same submission, never a second
  sealed row. Sealed revisions reject mutation in `cases`/`custody`/
  `evidence`; corrections are successor revisions (comparable via diff).
- **Tracking:** dispatch, reviewer receipt and official filing are separate
  rows/statuses on the submission; none implies another.
- **Signing (PR-15):** challenge binds actor (from session, never
  client-supplied), intent, role_ref, manifest digest and a short expiry;
  completion rechecks MFA, mandate (`check_action`), single-use, expiry and
  *freshness* — superseded revision or changed manifest ⇒ `412
  REVISION_SUPERSEDED` with `current_revision`. Refusal is a first-class
  signed outcome, retained beside signatures.
- **Decisions (PR-16):** intent enum + issuer/recorder separation + typed
  conditions; `EXTERNAL_AUTHORISATION` needs an external reference, a distinct
  issuer, independent verification, and all conditions met before
  `reliance_status` can be anything but blocked.

**Consequences.** The sealed manifest becomes the single byte-scope every
later artefact (signature, receipt, decision, export in Iteration 7) references,
so stale-tab, lost-response and receipt/authorisation conflations are answered
structurally rather than by UI care.

> **PR-13 audit amendment (ADR 18).** The PR-13 slice is hardened: a sealed
> revision's packet is the stored manifest/check run (never recomputed
> from live data), seal retries must carry the same destination/omissions
> or refuse, destination and shaped omissions are required at seal, the
> manifest binds the declaration assertion, receipts are terminal and
> idempotent with recorder identity and registry-unique references,
> official receipt requires prior dispatch, and tracking timestamps are
> validated instants. See
> [`18-sealed-packet-fidelity-and-tracking-integrity.md`](18-sealed-packet-fidelity-and-tracking-integrity.md).

> **PR-14 audit amendment (ADR 19).** The PR-14 review slice is hardened:
> assignees resolve to real, preparer-independent people, one active
> review per revision (idempotent retry), only the assignee raises
> questions, every question carries its single field, source clause and
> named next owner, completed reviews are terminal, and the asker can
> never resolve their own question. See
> [`19-review-assignment-and-question-integrity.md`](19-review-assignment-and-question-integrity.md).

> **PR-15 audit amendment (ADR 20).** Signing challenges bind sealed
> packets only (never live drafts), TTLs are server-bounded (1–30 min,
> no client crashes or born-expired challenges), delegation evidence is
> always server-derived, challenges cannot be created on superseded
> revisions, and signature history is insertion-ordered. The
> preview-then-supersede race still fails completion with 412. See
> [`20-signing-challenge-binding.md`](20-signing-challenge-binding.md).

> **PR-16 audit amendment (ADR 21).** Decision reliance is now
> window-aware (expired authorisations block instead of relying,
> future windows withhold reliance until a post-opening verify),
> issuers and packet linkage resolve before storage, the independent
> verifier re-attests condition fulfilment, the issuer cannot verify
> their own issuance, and duplicate external references per revision
> are idempotent. See
> [`21-decision-reliance-integrity.md`](21-decision-reliance-integrity.md).
