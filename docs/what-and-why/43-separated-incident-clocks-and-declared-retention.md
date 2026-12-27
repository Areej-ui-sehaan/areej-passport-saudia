# 43 — Separated incident clocks, declared retention and DPDP commencement

**Decision.** An incident is a row with its own clock, its own due time and its
own closure (`app/incidents.py`). A cyber incident runs six hours from the
notice; an environmental notice is due at the notice, because its obligation is
immediate. Closing one never closes the other. The logs an incident preserves
come from a declared retention register, and a log class with no declared period
cannot be preserved. Data-protection provisions carry a commencement date; a
provision not yet commenced is recorded as `NOT_COMMENCED` and cannot be relied
on. Minimisation is a scan of the signed payloads, not a claim.

## Why

A20 is written as a clock because the failure it guards against is a clock: a
single "incident" record with one "due date" makes it possible to notice a
qualifying cyber incident at 14:00, record an environmental notice against the
same object, and then close the object — silently satisfying the six-hour
obligation with a communication that was not the six-hour communication, or
vice versa. The two obligations have different issuers, different recipients and
different texts. They are not the same event.

The same reasoning applies to the two things that surround the clock. A promise
to "preserve logs for the required period" is worth nothing if the period is
remembered in a runbook; the period is now a row with a basis, and the incident
cites it. A promise to "comply with the DPDP Act" is worth nothing if it assumes
every provision is in force; commencement is a date, and a date can be absent.

## What was chosen

* **`None` means immediate.** `CLOCKS = {"cyber": 6.0, "environmental": None}`;
  the due time for an immediate obligation is its noticed time. There is no
  branch in which an immediate obligation acquires a window.
* **The due time is frozen at the notice.** It is computed once and stored, so
  a later policy change cannot move a deadline that has already started — and a
  late notification is measured against the due time it was given.
* **Closure is per incident, gated on that incident's notification.** The
  closure response lists what is still open, so a single green line cannot hide
  the other workflow.
* **Retention is declared, and undeclared means refused.** `422
  LOG_OBLIGATION_UNDECLARED` beats an invented number of days, and
  `preservation()` answers what an open incident keeps and until when.
* **Commencement is a fact with a version.** `dpdp.8.6` is in force from
  2025-11-13; `dpdp.16` has no notified date and therefore no obligation. A
  superseding version keeps the older row, so the register answers "what was in
  force on the day" as well as "what is in force now".
* **Incident actions are exempt from the reliance gate.** Raising and closing an
  incident is exactly what an operator does while a dependency is unavailable;
  a gate that blocked it would make the outage harder to record than to ignore.
* **Minimisation is executable.** The scan reads the audit payloads and reports
  the forbidden leaf fields with their paths; the seeded history must come back
  `MINIMAL`, and a planted token must come back as a finding.

## Consequences

* Two more rows in the operator's world (`INCIDENT_OPENED`, `INCIDENT_NOTIFIED`,
  `INCIDENT_CLOSED`) and three tables the export package can carry.
* Retention cannot be asserted in prose any more: a class used by an incident
  must exist in `log_retention_obligations`, and the fixture declares five.
* The DPDP register is now part of the record set. A new provision needs a
  version, a basis reference and a commencement date, or it stays visibly
  uncommenced.
* The clinical caution: this module records clocks and states. It does not
  decide whether an incident is notifiable — that stays with the responsible
  officer, and the row records who noticed it.
