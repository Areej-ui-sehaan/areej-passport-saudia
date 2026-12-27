# ADR 37 — Exemptions, severability and the third-party procedure behind a
public-authority disclosure

Status: accepted (2026-12-27). Applies to PRD §23 (Retention, rights and
deletion: the "Public-authority disclosure" record class and the Disclosure
lifecycle row) and the PR-27 row of PRD §10.

## Context

PR-27's first slice separated restricted, shared and releasable fields,
recorded an authority reference and a category list, required an independent
second check, and produced a signed derivative that can never claim original
completeness. That answered the acceptance test.

PRD §23 asks for more than an authority reference: the record class carries
the obligation to "support exemptions, severability and relevant third-party
procedures under sections 8, 10 and 11" of the Right to Information Act, and
to treat "a private contractor's confidentiality mark" as "not an automatic
veto or release". A category list plus free-text authority cannot show any of
that: a reader cannot tell which exemption a withheld field relied on, whether
the record could have been severed, or whether a third party was heard.

## Decision

1. **Exemptions are data, not prose.** Each withheld category carries a clause
   from a closed list (s.8(1)(a)–(j), s.9) and a basis, stored against the
   review. A public-authority review cannot be requested without them. The
   clause list lives in code so an unsupported citation is refused rather than
   archived.
2. **The public-interest override releases rather than withholds.** s.8(2) is
   modelled separately from an exemption: it needs its own basis and it
   removes the category from the omission set. This is the one place where a
   review makes a package *larger*, and it is visible as
   `released_by_override`.
3. **Severability is stated.** s.10 puts a duty on the public information
   officer to sever, and to explain when severance is impossible. The decision
   therefore records `PARTIAL_RELEASE` (the default when something is
   withheld), `FULL_RELEASE` (nothing withheld) or `WITHHELD_IN_FULL` (with a
   reason). A mismatch between the omissions and the stated route is refused.
4. **Third parties are heard, and their answer is not the decision.** s.11
   gives the served party a window to represent; the decision waits for the
   window, or for that party's written waiver. An objection is answered on the
   statute: the reviewer must cite the clause and the reasons for releasing
   anyway. A confidentiality mark must be recorded with a clause-based
   treatment, and a decision that treats the mark as determinative — in either
   direction — is refused.
5. **The assertion about third parties is visible.** A review with no notice
   served records `third_party_procedure: "NONE_RECORDED"` and lists the
   parties whose material the pilot can see (`third_parties_detected`). This
   is deliberately weaker than automatic detection: the pilot cannot reliably
   attribute every field to a source organisation, so it records who asserted
   what instead of pretending to know.
6. **The original is untouched.** Review and derivation add rows and a new
   package; the source package keeps its digest and its completeness claim,
   and the same approved review reproduces the same limited digest.

## Consequences

- A withheld field can now be defended line by line: category, clause, basis,
  override or not, severability route, notice, representation, mark treatment.
- The decision basis is frozen into the review (`decision_basis_json`), so the
  procedure that was followed at the time survives later changes to the
  register or to the party list.
- Open items stay open on purpose: the pilot supports the third-party
  procedure but does not auto-detect third-party material, does not compute
  the five-day notice clock separately from the ten-day representation
  window, and does not model a public authority's internal appeal under
  s.19. Those are recorded here rather than implied by silence.
