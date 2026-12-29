# 57 — An identity that cannot fail is not evidence

The obvious way to build "double-entry reconciliation" for a discharge case is to
compare the custody module's total against the sum of the custody module's
buckets. It balances. It always balances — the module puts anything it cannot
account for into "in transit", so the buckets are defined to add up to the total.
The check is a tautology dressed as a control, and it will keep passing on the day
the numbers are wrong, because it is not measuring the numbers. It is measuring
the module's arithmetic on itself.

This is worth stating plainly because tautological reconciliations are the easiest
kind to build and the hardest to notice. They produce green ticks, they satisfy
"we reconcile daily", and they fail exactly when they are needed. The test for a
control is not "does it pass?" but **"what would make it fail?"** If nothing can,
it is decoration.

So G2's reconciliation uses two routes that can disagree:

* sum `consignments.declared_litres` by hand — one row per dispatch;
* compute opening balance, less the site balance, plus what came back — a route
  that never reads the consignment column.

Two independent routes to "litres that left the site". Shorten a receipt behind
the module's back and the second route moves while the first does not: the
difference is the finding. That test is in the suite, and it fails when the check
stops working, which is the only reason to trust it when it passes.

The module's own bucket split is still reported — it is useful, and a reader wants
to see accepted/returned/rejected/in-transit/internal — but it is labelled *"the
module keeps this split consistent by construction; it is reported, not relied
on."* A number can be worth showing without being worth trusting.

Two smaller instances of the same discipline came out of this row.

**A test that asserts nothing must say so.** A printed validity is inclusive on
its first and last day, and stops the day after — unless a recorded determination
speaks to continuing validity, in which case the printed date is not the boundary
at all. Asserting "not ok after the printed date" there would have been testing
the fixture, not the rule. Those cases are recorded as `skipped` **with the
reason**, so the count of executed tests is honest, and the reader can see which
instruments had no boundary left to test.

**An acceptance that examined nothing is not a pass.** A case with no evidence
files has not had its laboratory scope checked. G2 can still be signed — there was
nothing to attest — but the record lists `a18_result` under `nothing_checked`, so
the signature never implies an examination that did not happen. The alternative,
counting "no rows" as success, is how a gate ends up certifying a laboratory
system that was never switched on.

The general rule for the remaining gates: **a record must be able to fail.** If
every path through an item ends in `PASS`, the item is not evidence, and a gate
signed on it is a signature about the menu rather than the meal.
