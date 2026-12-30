# 68 — A lead is a citation, not a conclusion

Public records are how an investigation starts and how it can go wrong. A committee
minute that mentions a data-centre project at a site is worth a great deal: it names a
parcel, a stage, a document reference and a date, and it tells a team where to ask next.
It is also worth nothing as proof. It does not establish that the project discharges
anywhere, that any treatment plant accepts its water, or that anything happened. The
distance between those two statements is the whole of Delivery Plan §02, and the failure
mode is always the same: the minute gets stored as "documentation", and six weeks later
somebody cites it as the basis for a determination it was never able to support.

Three habits produce that failure, and this ADR refuses each one.

**Storing only the positive claim.** A register that records what a document establishes
and stops there has silently converted every limit into an omission. So a lead stores
**what it does not establish** as a required field. That sentence is not a disclaimer; it
is the useful part. "A proposed STP does not answer whether an industrial flush is within
scope" is the difference between an interview question and a false assurance, and a
document that cannot be given such a sentence has not been read closely enough to be
recorded.

**Letting a citation stand in for the thing.** Nothing here lets a lead satisfy a
requirement, because the honest answer is a constant: `satisfies` is `false` for every
lead in every state. What varies is whether the **operative document** — the order, the
schedule, the amendment, the correspondence — has been supplied, matches the subject on
parcel, phase, point and stream, and was in force on the activity date. Those are three
checkable facts; "the minutes say it was discussed" is not one of them. Even after
promotion the lead still satisfies nothing: the instrument does, and the lead's job is to
be the citation that pointed at it.

**Turning form optionality into an exemption.** §02 names this directly. A drainage
application whose upload fields are non-mandatory has not exempted anybody; it has
described a form. The product's rule is that an absence of a document is an absence, not a
permission — an exemption must be named with its basis (PR-42), and a missing instrument
cannot be inferred from a missing field. A lead inherits that discipline: not supplying
the operative document is `OPERATIVE_ORDER_NOT_SUPPLIED`, and no state of the register
converts it into coverage.

Two further decisions follow.

**Validity is three states, not two.** Published minutes usually state no validity at all.
Reporting that as "expired" would invent a fact, and reporting it as "valid" would invent
a worse one. `VALIDITY_UNSTATED` is its own answer with its own next action, because the
question §02 asks — *was this the document in force when the activity happened?* — has
three honest answers: yes, no, and the document cannot say.

**Contradictions are preserved.** A record that disagrees with itself is more informative
than a tidy one, and a register that resolves the disagreement automatically has made a
decision nobody is accountable for. So both sides stay, the disagreement is a row naming
both references and the subject, and closing it takes a **later** document — an act by a
person, recorded with their name, not a merge rule.

**And the boundary.** No named company is represented as a customer or a violator. There
is no field for it and a body carrying one is refused. A product that records what a
public document says about a site stays usable in a dispute; a product that starts
characterising businesses has taken a side it cannot evidence, in a forum whose rules it
does not set. That is the same reason the evidence ladder (ADR 67) refuses to claim
admissibility: report what the record shows, and leave the verdict to somebody who is
accountable for it.
