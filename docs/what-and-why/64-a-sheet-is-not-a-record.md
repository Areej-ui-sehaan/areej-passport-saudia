# 64 — A sheet is not a record, and a blank is not an answer

Delivery Plan §01 asks the first customer to be able to show *an actual commissioning
register*. A customer who already has one arrives with a spreadsheet their engineers
have used for a season. The temptation is to treat that file as the record and skip
the product's own discipline; the opposite mistake is to reject it and ask for a
season of retyping. Four decisions keep the read honest.

**A sheet is a claim about the past; a draft is where a claim is examined.** An
imported row does not become a signed case, a submission or a decision — it becomes a
draft through the same `cases.create_batch`/`cases.set_quantity` use-cases a typed
case uses, so PR-05 identity, PR-06 quantity capture and the audit journal apply
unchanged. The raw cells are stored verbatim (`raw_json`) beside the parsed columns,
because "what the customer wrote" and "what we understood" are two different facts and
only one of them can be regenerated.

**A site label is unproved until something in the project proves it.** The import
names the site as the sheet spells it, and that label must match the project name, the
facility id on its authority profiles, or an asset id/alias already bound to a profile
or a revision. A whole file for another site is refused before a row is read
(`SITE_LABEL_NOT_THIS_PROJECT`); one row naming another site is a refused row
(`SITE_NOT_THIS_PROJECT`). This is PRD §4's "reuse a tank name on another site"
hazard, and the alternative — a fuzzy match on a name — is how a wastewater register
quietly acquires a neighbouring plant's events.

**A refused line is still a line.** The row stays in the table with its reasons, and
the import counts it. An importer that drops a malformed row is indistinguishable from
one that never saw it, and the customer's own reconciliation starts from their file's
line count. This is also why a row whose width differs from its header is refused
(`ROW_WIDTH_MISMATCH`) rather than padded: in a CSV, an unquoted comma is either a
mistake or a different column, and guessing which turns the file into something the
reviewer did not send.

**A blank is not an outcome, and "unknown" is.** `accepted`, `refused`, `withdrawn`,
`superseded` and `unknown` are stored and counted; an empty outcome cell is refused
with `OUTCOME_NOT_RECORDED`, whose message asks for `unknown` if the outcome was never
recorded. §01's "record a refusal or change of plan as a valid business outcome" means
a refusal is data, not an error path — and the same discipline applies to the sheet's
silences. `declined` is read as `refused` **visibly**: the row records the mapping, so
a reader can disagree with it.

The same distinction governs the report. When the sheet has no `phase`, `route` or
`evidence_ref` column, the import says which columns are absent and the listing counts
how many imported cases cannot answer each of §01's attributes (`unrecorded`). A
register that cannot answer "which route" now says so, instead of returning a
plausible-looking row with an empty field that a reader fills in from memory.

**The same bytes are one import, and a caller's digest is checked rather than
trusted.** The content digest is the idempotency key for a project and site, so a
retry after a lost response returns the first import; a `content_sha256` sent with the
file is compared to the bytes actually read (`CONTENT_DIGEST_MISMATCH`), because a
file that changed in transit is not the file the reviewer saw. A dry run stores its
report with its own state and creates nothing, so a rehearsal can be cited without
being mistaken for an import.
