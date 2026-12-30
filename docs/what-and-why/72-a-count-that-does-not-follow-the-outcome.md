# 72 — The unit is the case, and the count does not follow the outcome

Delivery Plan §03 sizes demand, but only after it fixes what is being counted:

> Use a **case** for one physically defined batch and its linked reviews through accountable
> closeout. One commissioning package may generate several cases. A correction, split sample,
> additional tanker trip or rejection is part of the same case unless physical lineage
> establishes a genuinely new batch. **Charge once for the agreed unit, regardless of
> outcome.** Keep a different ID for each route decision.

A pricing unit is the sort of thing that lives in a contract, a spreadsheet and somebody's
memory, and drifts between the three. Every sentence in that paragraph is a rule that can be
broken without anyone noticing until an invoice is disputed, and by then the record either
answers or it does not. So the unit is written down twice — as a rule in the module and as a
row in the table — and each rule has a refusal attached.

**The unit is the case the product already holds.** A batch, its revisions, its reviews, its
closeout. The alternative — a new "billable" object beside the case — would have created a
second truth about what happened, and the first thing a dispute would ask is which one is
real. The count points at the case, stores §03's own sentence as the unit string, and stores
the basis the parties agreed. A case with no recorded opening volume cannot be counted at
all: *"physically defined"* is a condition, not a description.

**Lineage decides sameness, and one relation is the exception.** A split sample, a merge, an
additional tanker trip and a replacement all stay inside one case; a `material_change` link is
the only thing that begins a genuinely new physical batch. This is exactly the vocabulary the
product already uses for material lineage, so the counting rule did not need a new model — it
needed to read the existing one and say which edges collapse the case and which do not. The
count records the exception explicitly (`separate_physical_batch: true` plus the reason), so
the one path to a second count is visible in the register rather than implicit in a graph.

**A package can never be the unit.** The temptation to count packages is strong — one
commissioning package is a tidy line item — and §03 forbids it in a sentence, because a
package may generate several cases. So `PACKAGE_IS_NOT_A_UNIT` is a refusal with the next
action *count the cases it contains*, and `package_ref` is a grouping, never a unit.

**The count does not follow the outcome, in either direction.** This is the rule that earns
the module. Charging again because a case failed is the error §03 names; un-counting a case
because it failed is the same error with a friendlier motive, and both would make the register
a record of outcomes rather than of units. So the count stores the outcome it was recorded at
(`OPEN`, or a closeout verdict), the report shows the outcome now, and a re-count after a
`BLOCKED` closeout is refused with *both* outcomes on the refusal — `OPEN → BLOCKED` — and the
next action is to reference the existing count. The report lists the cases whose outcome
moved. A reader can then see the count and the failure side by side, which is the honest
shape: one unit, one charge, one case that did not close cleanly.

**Two mechanisms make "once" structural.** A partial unique index on active counts means the
storage layer refuses a second active count even if a caller skips the service. Withdrawal is
a separate act with its own basis, so a count recorded in error stays visible as wrong instead
of disappearing from a total — and because the index covers only active rows, a case whose
wrong count was withdrawn can be counted again. That is the correction path §03 needs without
giving up the invariant that a case carries at most one live count.

**Route decisions keep their own identifiers.** A case is counted once; the decisions behind
it are not collapsed. The count carries the assessments it relied on by id, the same
assessment twice is refused as a duplicated reference, and an assessment from another project
is refused so a count cannot rest on a decision nobody can open.

What this does not do is price anything. There is no amount, no currency, no invoice and no
payment state in the table or the module: the register answers *what is a unit and is it
counted*, and the money stays in the contract where the parties put it.
