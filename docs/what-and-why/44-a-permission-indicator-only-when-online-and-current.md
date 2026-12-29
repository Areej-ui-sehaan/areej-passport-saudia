# 44 — A permission indicator only when online and current

**Decision.** The field receipt (`app/field.py`) carries a permission indicator
only when the status computation says an authority is on file **and** the reader
is online. Offline it carries none, and says so in the reader's language. The
duty contact comes from the operations roster, so it survives the disconnection.
Participation is computed from acts — a sealed revision and a verified decision
on exactly that revision — and an uploaded artefact never moves a count.

## Why

A21's test is a disconnection: *disconnect after a Marathi receipt screen; any
indicator suggesting current permission must disappear; the user locates the
duty contact; an uploaded receiver letter does not increase the jointly signed
count.* Each clause names a way a field screen lies.

* **A cached badge is a lie with a timestamp.** The previous pages rendered the
  status view directly, so a stale response still looked like current authority.
  A permission indicator is therefore not a rendering of yesterday's answer; it
  is gated on the connection that produced it.
* **A contact buried behind a network call is not a fallback.** The one thing a
  person needs with no signal is who to call. That must come from data the
  device already has, which is why the roster — not the status view — supplies
  it.
* **An upload is not an agreement.** A receiver letter uploaded into the case is
  evidence that the receiver wrote something. Counting it as a joint act would
  turn the pilot's headline metric into a measure of how often people upload
  PDFs.

## What was chosen

* **A complete catalogue per locale.** Every screen string exists in `en-IN` and
  `mr-IN`; `strings("hi-IN")` raises `LOCALE_UNSUPPORTED` rather than falling
  back key by key. A half-translated screen is worse than an untranslated one
  because it looks finished.
* **`POSITIVE_LEADING` plus `online`.** Two conditions, both required, and the
  withheld case produces a sentence (`permission_withheld`) instead of an empty
  region — a person must be able to tell "no permission" from "not loaded".
* **The receipt is data, not a template.** `GET /v1/field/receipts/{batch}` is
  the screen; the page renders it. The tests assert on the endpoint, and the
  page is one of the audited core paths.
* **Four participation modes with stated meanings**, and `uploads_do_not_count:
  true` in the report itself, tested by inserting an artefact and requiring the
  counts to be unchanged.

## Consequences

* A field screen can now be "honest and useless" — offline, with a case whose
  status is `HELD`, it shows no permission at all. That is the intended failure
  mode: the alternative is a screen that shows permission it cannot justify.
* Localisation is a hard gate on UI text: adding a string without both
  renderings fails the catalogue test.
* Participation reporting cannot be inflated by document uploads, so a future
  portfolio metric must be built on the four modes rather than on file counts.
* The page inherits the accessibility guarantees of PR-31 (196 checks over seven
  pages), including the audit's insistence that every result path announces
  through the status region.
