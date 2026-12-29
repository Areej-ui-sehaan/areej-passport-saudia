# 51 — A letterhead is not a recognition, and a handover is not a statute

**Decision.** Three questions that look like one are answered separately, each
from a different body of facts:

* **scope** — does a verified certificate cover the reported matrix?
* **recognition** — was the *laboratory* recognised for that matrix on the date
  the sample was analysed?  (Register, not certificate.)
* **record kind** — for a statutory requirement, is there a record under a named
  provision?  A contractual custody chain is stored as exactly that and is
  refused (`CUSTODY_RECORD_IS_NOT_A_STATUTORY_RECORD`), never folded in.

And the date all three are checked against is the **sampling or test date**, not
the date the paperwork moved.  Deficiencies are preserved as their own rows.

## Why

The failure A18 describes is precise: a **valid** certificate whose scope
**excludes** the matrix.  Every civil answer to it is wrong in a different way.
Refusing the report loses what was submitted; correcting the certificate invents
a document; accepting it because the dates are good confuses validity with
applicability.  So the report stays, the scope verdict says
`MATRIX_NOT_IN_SCOPE`, and a permanent deficiency is what a later reader sees.

Recognition is the subtler half.  A certificate's letterhead is the issuer's
claim about itself — the same structure as a self-verified decision
(PR-16/PR-34).  If "is this lab accredited?" is answered by reading the
certificate, the answer is always yes.  So the platform keeps its own register:
accreditation reference, period, and the matrices it covers, which can be
**withdrawn** by an independent officer.  A laboratory recognised for drinking
water is not recognised for wastewater on the strength of a certificate that
says it tested wastewater.

The date matters for the same reason.  A scope applies to the sample and the
test; a report is often issued days later, and a certificate can expire in
between.  Verifying "at the issue time" quietly asks a different question from
the one a reviewer means.  The basis used (`sampled` / `tested` / `issued` /
`stated` / `recorded`) is reported beside the verdict so nobody has to guess.

Contractual custody and statutory records are different things with different
authors: a handover is between two parties about who holds a sample; a statutory
record is given under a provision by an authority, with an issuer, a reference
and exceptions.  PRD §13 says so explicitly ("The application cannot recreate
the statutory process, certify it or sign on behalf of a missing party").  A
platform that accepted a handover where a section-21 record was required would be
certifying a statutory process it cannot perform — so the refusal is a first-class
outcome, not an absence of data.

## What was chosen

* **`laboratories` + `laboratory_recognitions`** — name, accreditation reference,
  recognised period, matrix/parameter/method scopes, `recognised`/`withdrawn`
  status with its withdrawal basis.  A certificate may cite one
  (`laboratory_id`), and the citation must match the register
  (`ACCREDITATION_MISMATCH`).
* **`laboratory_recognition_at(lab, as_of)`** — answers at a date, so an expired
  or not-yet-valid recognition is visible rather than a boolean.
* **`verify_lab_scope(..., require_recognition=False)`** — scope and recognition
  reported separately (`recognition.status`, `recognition.reasons`,
  `recognition_established`).  Recognition reasons only count against the verdict
  when the question needs them, so the semantics of the older scope check are
  unchanged and a caller cannot accidentally assert recognition by asking about
  scope.
* **`_as_of_for`** — sampling date, then test date, then issue time, then now;
  the chosen basis is returned.  `record_evidence_file` gains `sampled_at` and
  `tested_at`, ordered and not in the future.
* **Independence** — the verifier must differ from the evidence recorder and from
  the certificate recorder (`403 VERIFIER_MUST_DIFFER`, with the field named).
  The attestation row records `verified_by`, `as_of`, `as_of_basis`,
  `recognition_status` and the reasons verbatim.
* **`official_references`** — `requirement_kind` is `statutory` or `contractual`
  and `is_statutory` is derived, never asserted.  A statutory record needs its
  `statutory_basis`, issuer, reference and date; a contractual one is stored as
  not statutory so the mandatory test can say which it found.
* **`mandatory_evidence_test(requirement_kind=...)`** — `laboratory_scope`
  (default, unchanged), `statutory` (scope + recognition + a statutory record),
  `contractual` (the custody chain alone, and a report with no sample is
  `CUSTODY_RECORD_MISSING` rather than vacuously satisfied).
* **`evidence_deficiencies`** — code from a catalogue plus a free-text reason;
  resolving one names the reference that closed it, and the row stays with
  `preserved = 1`.  Open deficiencies block reliance (`DEFICIENCY_PRESERVED`).

## Consequences

* `evidence_files` gains `sampled_at` and `tested_at`; `lab_certificates` gains
  `laboratory_id` and `accreditation_ref`; `evidence_attestations` gains the
  verification facts.  Legacy certificates cite no laboratory and read as
  `recognition.status = "unrecorded"` — honest, and not an accusation.
* `get_evidence_file` now returns deficiencies, official references and
  `is_statutory_record`, and the double projection that made
  `original_bytes_retained` read `False` for retained bytes is fixed, so
  "the report is preserved" is a fact a caller can check rather than a claim.
* Statutory requirements are stricter than anything the pilot previously
  enforced; nothing that was satisfied before is refused now unless the caller
  asks for the stricter question.
