# ADR 39 — Availability is measured, freshness is evidence, and a safety defect
blocks release

Status: accepted (2026-12-27). Applies to PRD §11 (Reliability and usability:
the PR-29 availability row, the status freshness objective and the rule that a
safety-relevant defect blocks release) and to the pilot targets in the same
section.

## Context

PRD §11 proposes pilot targets rather than asserting facts:

> Target 99.9% availability for core reads and writes. At 50 concurrent
> sessions and 100,000 case revisions, aim for a 95th-percentile response time
> under two seconds for case detail and three seconds for a normal commit,
> excluding external signing. Run a 30-minute mixed test with 10% writes and
> file workers active. Report the 50th, 95th and 99th percentiles, errors and
> sample sizes. A stale response cannot count as a successful live read.

Every one of those clauses is a statement about a *measurement*, and each is
easy to fake in the ordinary way: quote a p95 from a quiet laptop, count a
cached response as a live read, average a hold-visibility bug into a good
monthly percentage, or present a five-minute smoke test as the pilot run. The
section also carries a freshness objective — a hold visible within five
seconds for 95% of updates, revalidation at every sensitive action, and *after
30 seconds without confirmation hide any indication of current authority*.

This ADR records how the measurement is made so that the numbers mean what they
say.

## Decision

1. **A window is declared before the load is applied.** It freezes concurrency,
   corpus size, write ratio, file workers, planned duration and a sample floor.
   `pilot_profile` is true only when the window declares all of 50 sessions,
   100,000 case revisions and 30 minutes; the report repeats the declaration
   and adds a note when it is not the pilot profile. A rehearsal cannot be
   relabelled afterwards because the label was written first.
2. **Only named core operations are measured.** `case_detail`, `case_search`
   and `retention_obligations` are core reads; `case_commit` and
   `revision_add` are core writes, with budgets of 2000 ms and 3000 ms at the
   95th percentile. Signing operations are refused as samples
   (`NOT_A_CORE_OPERATION`) because PRD §11 excludes external signing latency —
   the exclusion is a property of the recorder, not of a spreadsheet.
3. **Freshness is evidence, not a flag.** A read sample carries `served_seq`
   (the committed sequence the response was served at) and `head_seq` (the head
   observed). The recorder derives staleness from those two numbers and refuses
   a sample without them (`FRESHNESS_UNRECORDED`), a read ahead of the head
   (`IMPOSSIBLE_FRESHNESS`), and a claimed freshness that contradicts the
   evidence (`FRESHNESS_CONTRADICTED`). A stale sample is counted in
   `stale_reads`, excluded from `successes`, and therefore lowers availability.
   A stale response cannot be added to the numerator by any caller.
4. **The served read proves its own watermark.** `read_case_detail` captures the
   committed head and assembles the case inside the same lock, so
   `served_seq == head_seq` is a fact about that read. The HTTP route
   `GET /v1/batches/{id}/live` returns the watermark with the case, so a client
   (and the harness) can report what it actually saw.
5. **Percentiles come with their sample size.** Nearest-rank p50/p95/p99/max
   per operation, plus `sample_size`, `successes`, `stale_reads`, `errors`,
   `timeouts`, `availability`, `error_rate` and `stale_rate` per window. A
   percentile reported without `n` is refused by construction: the report has
   no shape that omits it.
6. **Too little evidence is not a pass.** The verdict ladder is `BLOCKED` >
   `INSUFFICIENT_DATA` (below the sample floor, no reads, or no writes) >
   `FAIL` (availability short, p95 over budget, declared concurrency or corpus
   not reached, run shorter than declared, sample cap reached) > `PASS`.
7. **A safety-relevant defect blocks release whatever the percentages say.** A
   defect is recorded against the window as `SAFETY_RELEVANT` or `NON_SAFETY`.
   The first makes an open window read `BLOCKED` immediately and a closed
   report `BLOCKED` with `blocking_reasons: ["SAFETY_RELEVANT_DEFECT"]` even at
   100% availability; the second is recorded and reported without blocking.
8. **The release gate wants the pilot profile or an accepted lesser one.**
   `GET /v1/reliability/status` reports `release_blocked`, `blocking_reasons`,
   `next_actions` and `gate_basis`. No closed measurement blocks
   (`NO_CLOSED_MEASUREMENT`); a non-`PASS` verdict blocks with its reasons; and
   a `PASS` that measured a lesser profile blocks
   (`NO_PILOT_PROFILE_MEASUREMENT`, next action `RUN_PILOT_PROFILE_TEST`) until
   the partner confirmation PRD §11 asks for is recorded against the window
   (`POST …/accept-profile` with a basis and who confirmed hosting, traffic and
   support assumptions). Then `gate_basis` is `PILOT_PROFILE_PASS` or
   `ACCEPTED_PROFILE_PASS`.
9. **Freshness is hidden when it cannot be confirmed.** `freshness_state`
   answers `LIVE`, `STALE` or `UNCONFIRMED`, and a confirmation older than 30
   seconds is `UNCONFIRMED` — the view may not indicate current authority. The
   served block states `stale_after_seconds: 30` so a client can implement the
   same rule without guessing.

## Consequences

- The pilot report is auditable: the declared profile, the sample sizes, the
  per-operation percentiles, the error and stale counts, the defects and the
  reasons for the verdict are one stored document, and the window's audit
  events record when it opened, what was sampled (counts), and why it closed.
- The measurement corpus is data, not case history: ids are prefixed
  `CORPUS-`, batches carry `event_purpose='AVAILABILITY_CORPUS'`, and one
  `MEASUREMENT_CORPUS_BUILT` event records the counts. Creating 100,000
  revisions through the case API would write 100,000 audit events and would
  measure the corpus builder rather than the reads.
- A stale read now costs availability, which is the intended incentive: fixing
  cache invalidation improves the measured number instead of hiding inside it.
- Verdicts are honest about scope. A rehearsal can `PASS` its own profile and
  still keep the gate shut; the report says so in one line.

## Rehearsal (development sandbox, not the pilot profile)

A 3-minute run at the pilot's *shape* — 50 sessions, 100,000 case revisions,
10% writes, 4 file workers — through `python3 -m app.loadtest`:

| | samples | p50 | p95 | p99 | max | errors | stale |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `case_detail` | 313,333 | 0.26 ms | 129.1 ms | 292.3 ms | 1,126.9 ms | 0 | 0 |
| `case_commit` | 34,720 | 24.3 ms | 318.0 ms | 517.1 ms | 1,299.8 ms | 0 | 0 |

348,053 samples, availability 1.0 (no errors, no stale reads), 4 file workers
reading 59,037 blocks (≈232 GiB). Verdict `PASS` for the declared profile;
`pilot_profile: false` because the duration was 3 minutes, so the release gate
stayed shut (`NO_PILOT_PROFILE_MEASUREMENT`) until a lesser profile is
accepted with its basis. That is the intended result: it demonstrates the
harness and the accounting, and it does not claim the pilot target.

## Open items

- The pilot store is a single-node SQLite database behind one connection and a
  re-entrant lock; 50 "concurrent" sessions queue on that lock. The rehearsal's
  absolute latencies are therefore a floor for the software path, not a
  hosting prediction, and the report says so in its notes.
- File workers model IO contention rather than reading the archive's stored
  originals; the report states how much they read.
- No replica or cache exists yet, so staleness is exercised by ingestion and by
  the freshness state machine rather than by lagging reads.
- The 5-second hold-visibility objective is a connected-client concern (PR-31's
  surface); this ADR implements the 30-second unconfirmed rule and the
  watermark a client needs to apply either.
