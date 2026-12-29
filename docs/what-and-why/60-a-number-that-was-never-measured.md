# 60 — A number that was never measured is a placeholder

G5 is the only gate whose evidence is **commercial**: case counts by participation
mode, staff burden, price realised, and the policy the next project runs under. All
four are numbers somebody would like to be good, which makes all four the kind of
claim that gets rounded in its own favour. Four decisions follow, and they are the
same decision four times: *publish only what was observed, and say which part was
not.*

**A count of zero is a count; a share is not.** Participation is reported per mode
because a headline percentage hides which mode the remainder sits in. So G5 carries
whole-number counts for all four modes, reconciles each against the cases carrying
that mode, and checks that the four sum to the case total. An uploaded receiver
letter is listed with `counted: false` and the reason, because "counted" and
"recorded" are different words and the difference is exactly what A21 litigated.

**A burden that was estimated is not a measurement.** The delivery plan asks for
active preparation and review minutes per organisation, with waiting excluded. So a
measurement is a row: the organisation, its role, the active minutes, the waiting
minutes, the basis it was taken from, and the person who took it. The record then
publishes the median of active minutes *beside* the median including waiting, and
the check recomputes the published figure from the rows — if the code were ever
changed to publish the sum, the two numbers would part company. Two consequences
matter more than the arithmetic:

* abstentions stay in the denominator — a case nobody signed still cost somebody
  time, and dropping it is how a burden figure improves itself;
* a declared baseline that is missed **fails the item**. The delivery plan gives
  the targets (contractor median falls 20% or more, utility median rises by at most
  five minutes) and the baseline's role picks which target applies. The failure
  names the hurdle. A record that said "target missed" while the gate passed would
  be the softening this whole system exists to prevent.

Where no baseline is declared, the comparison is `null` rather than `0` — the same
rule as PR-40's median hours, for the same reason: an absent measurement and a
measured nothing look identical when both are printed as zero.

**A price agreed after the result is not a price realised.** The commercial basis
is a versioned term — next project, policy, receiver mode, price basis and amount,
the agreement it comes from, and the baselines — and declaring a new term
supersedes the one before it, so a term cannot be edited into retrospect. The
sharpest check in the row compares the term's declaration date to the seal on the
first counted case: if the price was agreed afterwards, it was negotiated against a
result. And only a *jointly signed* case is charged: a case nobody authorised is
not a delivery, and it is named in `not_counted` rather than quietly priced.

**Inheritance is about dates, not emptiness.** "A new project may reuse data
structures and fixture logic. It may not inherit a prior site's discharge
permissions." The tempting implementation is to require the next project to be
empty, which is wrong twice: a real next project starts recording its own evidence
on day one, and an emptiness check would fail it for doing the right thing. So the
check is temporal and relational — nothing on the next project predates the next
project, and nothing is shared with the one being closed. A copied standing
determination carries its old `created_at`, and that is what catches it.

Two smaller notes.

G5 follows G4's rule on `NOTHING_TO_CHECK`: a project with no case has no delivery
whose burden could be measured, and the record says so rather than manufacturing a
zero. G5 also inherits G4's boundary — recording needs a grant, and every grant
consults `operations.reliance_block`, so no closeout observation is written while a
blocking dependency is down.

That completes the five gates. G1 attested the facts of a site, G2 the things that
run, G3 the archive, G4 the arrangements around it, G5 the terms it was delivered
on. Each one refuses item names in place of records (`GATE_EVIDENCE_UNRESOLVED`),
each one names the owner who can close what failed, and each one says plainly which
part of itself was not observed. That last habit is the thing worth carrying out of
this project: a gate that can only report success is not a gate.
