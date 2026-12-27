# 41 — Access as a checkable property: rendered pages and an audit that fails

**Decision.** The pilot's web surface is rendered in Python (`app/ui.py`) and
its accessibility is *audited from the markup that ships*
(`app/accessibility.py`), with the audit published as JSON
(`GET /v1/accessibility/audit`), as a page (`/app/audit`) and as a command
(`python3 -m app.accessibility`). The old static demo page is deleted.

## Why

PRD §11 asks for something unusually concrete: a person must be able to
complete a return, a stop report and an export with a keyboard and a screen
reader; at 200% zoom no decision text may be hidden; status may never depend on
colour. That is a property of the rendered page, not of a policy document, and
the previous surface — a 188-line demo with a banner, identity buttons and an
assessment runner — could not even attempt it.

There were two ways to satisfy the row. Write the pages by hand and assert in
prose that they conform; or make conformance a computed result. The first is
common and worthless: the claim drifts from the markup the first time anyone
edits a template, and nobody notices because nothing fails.

## What was chosen

* **One source for what ships.** Pages are Python functions returning HTML; the
  server, the tests and the audit all read the same strings. There is no
  template file to diverge from the audited copy.
* **Structural rules, tagged by criterion.** The audit parses the HTML and the
  `<style>` block and produces findings for `3.1.1`, `2.4.1`, `1.4.10`, `2.4.7`
  and the rest, each with evidence — the measured ratio, the selector, the
  control id. 140 checks over 5 pages on this release.
* **Defect injection in the tests.** Fourteen tests take the real page, remove
  a skip link, set `outline: none`, add `user-scalable=no`, drop a label, make a
  badge a bare colour, pin text to one line, enable the sign control early —
  and require the matching rule to fail. An audit that cannot fail is decoration.
* **Measured contrast, not asserted.** Eleven text pairs and eight non-text
  pairs are recomputed from their hex values on every audit run; a pair whose
  colour is no longer in the stylesheet fails. The dark header needed its own
  ring (`#ffd166`, 9.29:1) because the general focus colour measured 1.97:1
  there — the check found that, the prose would not have.
* **Honesty about the residue.** Two criteria (`2.1.2` keyboard trap, `3.2.6`
  consistent help) are listed as manual, and `limits` says in words that speech
  order, live-region timing and keyboard traps were not established by a person
  with a screen reader. The manual script in `docs/pr-31.md` is the procedure
  that closes them.

## Consequences

* Every future UI change must keep the audit green; a regression in the core
  paths now fails a test rather than escaping review.
* The pages must stay dependency-free: no build step, no remote asset, no
  framework. This is a constraint on convenience, accepted because the paths
  must work on a low-bandwidth site laptop and be auditable by string.
* The audit covers structure, not aesthetics. It will happily pass an ugly page;
  it will not pass an inaccessible one.
* Adding a criterion means adding a rule *and* a defect-injection test for it,
  or the criterion stays in `manual`.
