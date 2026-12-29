<!-- The pull-request body for this branch, kept in the repository because the
     GitHub integration token in this session is read-only: `gh pr create`
     fails with "Resource not accessible by integration". Open the PR from
     this branch with this body when the token permits it. -->

Implements the two PRD §11 rows that were still missing, and closes the §01 gap
the conformance audit found.

## PR-39 — Incident clocks (A20)

An incident is a row with its own clock, due time and closure.

- cyber: noticed 14:00 IST → due 20:00 IST (six hours)
- environmental: immediate → due at the notice, never stretched into a window
- closing one workflow leaves the other open and named in `still_open`
- the due time is computed once at the notice and stored
- notifications carry reference, channel and their own lateness; closure is
  refused with `409 NOTIFICATION_MISSING` before them
- retention is declared: an incident preserves the classes the register names,
  and an undeclared class is refused (`422 LOG_OBLIGATION_UNDECLARED`)
- DPDP provisions carry commencement dates (`dpdp.8.6` IN_FORCE, `dpdp.16`
  NOT_COMMENCED) and a superseding version keeps the older row
- minimisation is a scan of signed payloads: seeded history minimal, a planted
  token is a finding with its path, an unparseable payload is its own finding
- incident actions are exempt from the PR-32 reliance gate

## PR-40 — Field comprehension (A21)

- `GET /v1/field/receipts/{batch}?locale=&online=`: every string in `en-IN` or
  `mr-IN`, no per-key fallback (`LOCALE_UNSUPPORTED` instead)
- permission indicators only when the status names an authority on file **and**
  the reader is online; offline the receipt says why in the reader's language
  and keeps the duty contact (which came from the roster, not the network)
- channel register with the reference that makes each channel official
- participation by mode, computed from acts; `uploads_do_not_count: true`
- `/app/field` is the seventh audited core path

## §01 — the withdrawal record

`decision_withdrawals` is its own signed record: it names the decision it
withdraws, must come from that decision's issuer (`ISSUER_MISMATCH`), may only
target a verified authorisation, is verified by an officer who is not the
recorder, and is the only thing that removes the authorisation from the status
computation, which then reports `EXTERNAL_AUTHORISATION_WITHDRAWN`.
Routes: `POST /v1/decisions/{id}/withdraw`, `GET /v1/decisions/{id}/withdrawals`,
`GET /v1/decision-withdrawals/{id}`, `POST /v1/decision-withdrawals/{id}/verify`.

## Verification

```
$ python3 -m unittest discover -s tests -t .
Ran 908 tests in 185.1s
OK

$ python3 -m app.accessibility report
result: 196/196 structural checks passed across 7 pages; 21 criteria covered,
2 left to manual testing; 200% zoom hides no decision text: yes.
RESULT PASS
```

Docs: `docs/pr-39.md`, `docs/pr-40.md`, ADR 43 (separated clocks and declared
retention), ADR 44 (permission only when online and current), ADR 45 (a
withdrawal is its own signed record), README sections for PR 39, PR 40 and the
§01 withdrawal record.

## §14 — a later decision references the previous one

`decisions.supersedes_decision_id`, accepted on `POST /v1/decisions`:

- must exist (`SUPERSEDES_UNKNOWN`), be verified (`SUPERSEDES_NOT_VERIFIED`),
  be on the same batch (`SUPERSEDES_OTHER_BATCH`), and have no successor of its
  own (`ALREADY_SUPERSEDED`)
- the successor carries **its own** issuer, reference and verification
- a superseded decision leaves `applicable_authorisations` before refusals and
  authorisations are classified; `status.decisions.superseded` reports the chain
  (`decision_id` → `superseded_by`) across the batch's revisions
- the `DECISION_RECORDED` event payload carries the link

## Verification (final)

```
$ python3 -m unittest discover -s tests -t .
Ran 908 tests in 185.1s
OK

$ python3 -m app.accessibility report
result: 196/196 structural checks passed across 7 pages; 21 criteria covered,
2 left to manual testing; 200% zoom hides no decision text: yes.
RESULT PASS
```

Docs: `docs/pr-39.md`, `docs/pr-40.md`, `docs/section-01-conformance.md` (the
§01 audit gap by gap), ADR 43, 44, 45, 46, README sections for PR 39, PR 40 and
§01/§14.
