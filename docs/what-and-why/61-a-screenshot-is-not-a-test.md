# 61 — A screenshot is not a test, and a waiver is not a sentence

The five gates each attest one thing about a project. PRD §31 asks for the artefact
that consumes them and hands it to two organisations, and the temptation with that
artefact is enormous: it is a *summary*, and summaries are where evidence goes to be
softened. Four decisions keep this one honest, and each of them is a refusal the
product makes in public.

**A pass is three artefacts, and they have to agree.** §29 says a test passes only
when "the visible result, persisted events and independent export agree", and that
"a screenshot alone is insufficient test evidence". A schema cannot check
*agreement* — only a human reads the three and decides. But a schema can insist
there are three, that they are three different records, and that the person
approving is not the person who ran it. That moves the bar from "somebody said it
passed" to "somebody other than the runner said these three things are the same
thing". It is not proof; it is the smallest structure in which proof is possible.

**Keep the failure visible.** §31 says so in five words, and implementations lose it
in the first refactor: a retest replaces the result, the failed row is tidied away,
and six months later the release looks as though it always worked. Here a retest is
a new row pointing at the failed one; the failed row is never edited, and the
standing result is whichever row was recorded last. A release that cannot show its
own failures cannot show its own fixes.

**Severity 0 cannot be waived, and the class belongs to the test.** §31 names the
consequences — false authority, lost stop information, exposed protected records,
unrecoverable evidence — and then says three of them "cannot be waived into
production". The implementation detail that matters is *where the class lives*: on
the test, not on the request. A waiver that could name its own class would let the
person granting it decide how serious the failure was, which is precisely the
decision §31 removes from them. A02 — an allocation counted twice — is waivable with
a compensating control; A06 — a stop that did not take effect — is not waivable at
all, and the refusal quotes the sentence rather than a policy of ours.

**Order the refusals by consequence, not by code path.** The record refuses in the
order the PRD implies: gates first ("do not mark the pilot approved because this
document exists"), then the missing tests, then Severity 0, then the waivable
failures, then staleness. A reader who is told "a Severity 0 test failed" does not
also need to be told that A10's waiver is missing, and a refusal list sorted by
implementation accident teaches people to skim.

Two smaller things fell out of building it.

The **jurisdiction** field is refused unless it is the one this build supports, with
the reason attached. "Supported jurisdiction" is a claim with a boundary; a record
that names a jurisdiction the release has no instruction set for is a typographic
error with legal consequences.

**Staleness is narrow on purpose.** §32 asks for A14–A21 to be re-run "with every
affected release and before activating a new state or a materially different
receiver". Only those eight go stale on a trigger. It would be easy — and would feel
more rigorous — to mark all nineteen stale. It would also be inventing a rule the
PRD does not set, and the first time it cost a team a day of re-running A01 they
would rightly stop trusting the check.

The through-line with the gates holds: this record refuses item names in place of
records, names the owner of what it refuses, reports what it could not observe, and
answers the release meeting with a table that is computed rather than remembered.
What is new here is the last step in §31's arc — *both organisations receive the same
signed summary* — so the summary is built from the record alone and rendered
identically for both. A summary that changes depending on who is reading it is not a
summary; it is two positions with a shared title.
