# 42 — Operations: a dependency registry, a staffed alarm and a gate that fails closed

**Decision.** Every operational dependency the pilot has is a named row in one
registry (`app/operations.py:CHECKS`) that is evaluated, not drawn: a probe
answers `OK`, `DEGRADED` or `UNAVAILABLE`, and a check that *cannot answer* is
`UNAVAILABLE` rather than assumed healthy. A person can declare an interruption
through the API, the console or the command line; that declaration alerts the
owning and escalating groups with a contact reference, blocks new reliance in the
same transaction, and is reopened only by a close that names its evidence after
every required alert has been acknowledged through a direct channel.
`auth.check_action` consults `operations.reliance_block` at every non-exempt
commit point and answers `503 DEPENDENCY_UNAVAILABLE` naming the check.

## Why

PRD §11 asks for five operational facts to be *shown* and PRD §24 names the
signals with their triggers. Three things made the obvious implementations wrong:

* **A green dashboard is not evidence.** The pilot could report a healthy 95th
  percentile while its receipt journal was unreadable, because availability was
  measured and integrity was not. If a check's failure mode is "the probe threw",
  a dashboard that only renders successful probes is *most* green when the
  monitoring is broken.
* **The recovery gate had no way back.** PR-30 blocked reliance on an
  unreconciled copy and could reopen it only through a reconciliation, which no
  operator could trigger from a console. A gate with no visible door teaches
  people to bypass it.
* **"The alert went out" is not "someone knows".** PRD §19 separates dispatch
  from acknowledgement. A system that reopens reliance when a message was
  *sent* reproduces exactly the failure the pilot exists to prevent.

## What was chosen

* **One registry, three readers.** The CLI, `GET /v1/operations/checks` and the
  console all render `CHECKS`; a second list of dependencies would drift within a
  release.
* **States that distinguish absence from failure.** A probe that raises is
  `UNAVAILABLE`; a capability absent from this deployment (no journal
  configured, no signer key registered) is `DEGRADED`. Only four checks —
  database, current status, receipt journal, witnessed sequence — block
  reliance, so a slow queue or a missing signer key does not stop the pilot but
  is impossible to miss.
* **A declared interruption outranks a probe.** A check interrupted by a person
  reports `UNAVAILABLE` even if its probe happens to answer, and records
  `source: interrupted`, so a transient success cannot talk an operator out of an
  open incident.
* **A staffed window is arithmetic, in the contact's zone.** Coverage is computed
  (daytime, overnight wrap, weekday list, all-day) rather than stored as a
  boolean, because a roster that claims 24×7 coverage by configuration is the
  usual way a duty line is unattended.
* **Fallbacks are dated by drills.** Declaring an instruction resets it to
  `UNTESTED`; a failed drill leaves it untested with the failure visible; older
  than 180 days is `STALE`; missing is `MISSING` and an interruption without one
  is refused unless a person writes what is being done instead.
* **The exemptions are the repair path.** `operations_admin`, `recovery_admin`,
  `search`, `export_metadata`, `export_verify` and
  `restricted_disclosure_access` remain reachable while the gate is shut — a
  blocked copy must stay inspectable, or the gate converts a partial outage into
  a total one.
* **Alert one required recipient per group, with a reference.** Each alert names
  a contact, a channel and a reference (`+91-22-0000-0100 (fictional)`); the
  first recipient in each group is `required`, the rest are copies. An e-mail
  acknowledgement is refused outright (`ACK_CHANNEL_NOT_DIRECT`).

## Consequences

* Blocking reliance is now a two-source decision (recovery reconciliation and
  dependency health); a future change to either must keep both honest, and the
  tests assert that a journal-less deployment degrades rather than blocks while a
  witnessed gap blocks.
* Every new dependency needs an owner group, an escalation group, a fallback
  reference and a probe — or it does not belong in the registry. The registry's
  test refuses a spec without them.
* The console gains a path that must stay auditable. `/app/operations` is a core
  path and a sixth audited page (168 checks); a regression fails the access
  suite, not just this one.
* Seed data now asserts an operational fiction: five 24×7 contacts with test
  records and ten current fallbacks. Anything that changes the demo must keep
  the roster covered, or the roster check fails in every seeded test.
* `interrupt` and `close` write audit events with the incident, the dependency
  and the evidence reference, so the alarm and the way back are both reconstructable
  from the log.
* An unalerted interruption is recorded and blocks reliance. The operator sees
  `UNALERTED` in words and `uncovered` names the group in the signals; the pilot
  cannot silently treat an unfilled duty line as handled.
