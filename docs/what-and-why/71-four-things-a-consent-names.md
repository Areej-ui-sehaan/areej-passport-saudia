# 71 — A consent names four things, and a campus is not one of them

Delivery Plan §02 reads two MPCB committee minutes and a drainage application and extracts
a discipline rather than a finding:

> Match **phase, building, process and point** to the actual order. A campus name match
> cannot establish coverage for an extension.

Written as a product rule, that sentence is a list of dimensions. The product had four of
the six it needed — parcel, phase, point, stream — and a lead register that compared them
exactly. It could not say *which building* or *which process* an order was about, so an
order for one cooling loop and a consent for a whole campus met at the parcel and the
assessment called that coverage. The two dimensions the sentence names were the two the
product was missing, and their absence was invisible because nothing refused.

**A dimension is worth having only if it can refuse.** Adding `building_ref` and
`process_ref` as stored fields would have been decoration. What makes them dimensions is
that a mismatch stops the order satisfying the obligation, and that the assessment names
the reason: `BUILDING_MISMATCH`, `PROCESS_MISMATCH`. A reviewer reading `REVIEW_REQUIRED`
can see which of the eight things failed to line up, which is the difference between a
refusal someone can act on and a refusal someone learns to ignore.

**The refusal runs in both directions, and the second direction is the interesting one.**
A campus consent does not cover a building, which everybody expects. But an order for
Building B also does not cover a project that never says where its flush happens — not
because the order is wrong, but because coverage is a relation between two records, and one
of them is silent. §02's sentence is usually read as a warning about broad claims; it is
equally a warning about narrow ones. So `BUILDING_NOT_STATED_FOR_ACTIVITY` and
`PROCESS_NOT_STATED_FOR_ACTIVITY` are refusals, not findings left for later.

**A blank stays a narrowing.** The discipline PR-33 set survives: an instrument that says
nothing about a building does not thereby cover every building, and the finding still has
to carry the scope it relies on. The two new refusals do not change that rule; they close
the case where the order speaks and the activity does not, which is the case that produced
the invisibility in the first place.

**Exact comparison, on purpose.** `BLD-B` is not `bld-b`. Every register in this product
that has faced this choice — artefact ids in PR-56, site labels in PR-59, instrument
references in PR-60 — has chosen the exact refusal, because a register that normalises
building names will eventually merge two buildings, and the merged pair will be the one a
dispute turns on. A human can record the alias; the machine will not guess it.

**The citation's subject grows with the order's.** A lead is compared to the operative
document on six subject dimensions now, and `APPLICABILITY_MISMATCH` names the ones that
differ with both subjects beside them. One asymmetry is deliberate and tested: a lead that
names no building still promotes against a narrower order, because the order sits inside
the citation's scope and nothing is overstated — and the record keeps the lead's blank
rather than filling it in from whichever order happened to arrive.

What this does not do is model a consent. A consent also has conditions, quantities,
schedules and limits, and eight dimensions are not eight of everything. The claim is
narrower and defensible: the two dimensions §02 says a match needs, which the product did
not have, it now has — and a document that fails on either of them cannot quietly satisfy
anything.
