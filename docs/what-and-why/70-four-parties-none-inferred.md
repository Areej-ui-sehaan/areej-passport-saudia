# 70 — Four parties, none inferred

A notice is only a notice if it reaches the party it was meant for. That sounds trivial
until the party has to be named in a record, and the record has to survive an argument
about who was served. Delivery Plan §02 carries the lesson over from the Cheyenne case:

> The Cheyenne utility's public notice and the company's appeal illustrate why an **account
> holder**, **contractor**, **site operator** and **notice recipient** should be stored as
> different parties. The case supplies a useful dispute exercise.

The case is the whole reason this decision needs writing down. The utility published a
notice, the company appealed, and the fight was not about the water — it was about who
stood where. A record system that has collapsed those parties into one field cannot
reconstruct the argument, because it never held the distinctions the argument was made of.

**The addressee is a party that exists before any notice does.** The product had a
notice's recipient as two columns on the notice row, which means a project could not
answer "who are our notices served on?" until after somebody had drafted one — and the
answer it gave was whoever typed it that day. `notice_recipient` is now a standing role in
the party map, filled by a designation that carries the basis on which notices may be
served on that party. It is not in the required set: a project that serves no notices has
no addressee to name, and manufacturing one would be the same error as omitting it.

**No party is derived from another.** The whole temptation is that identity looks like
role: the customer is the account holder, so serve the account holder. That inference is
the one the appeal turned on, so it is refused by name —
`NOTICE_RECIPIENT_INFERRED` — on the API, in the CLI and on the generic party-write path
alike. There is no `same_as` shortcut and no default, because a default is an inference
with a friendlier name.

**The basis is stored, so a dispute can attack it.** A designation without a basis is
refused `MISSING_SERVICE_BASIS`: naming a party as the one notices may be served on is a
claim about an instrument — a clause, a provision, a standing arrangement — and a claim
with no instrument behind it is a guess. When a formal notice is served on a party other
than the designated one, the caller must state that basis, and the notice keeps it, and
the audit event keeps it beside the state it was served under. The difference between
"the record says the notice was served without a stated basis" and "the record cannot say"
is the difference this module exists to create: one is a finding, the other is a gap.

**Overlaps are reported, never silently merged and never forbidden.** One organisation can
genuinely be the contractor *and* the addressee. Refusing that would make the product
unusable for the ordinary case; permitting it silently would make the record lie about how
many parties there are. So `separation` returns `collapsed` with the roles named and
`explicit: true`, and reports both `recorded` (two roles) and `distinct_parties` (one legal
person). A reader can then ask the only question that matters — was that the same party, or
was it assumed? — and the record can answer it.

Two boundaries keep the module honest. It does not evaluate the basis: whether a particular
clause authorises service on a particular party is a legal question, and the product
supports the decision without making it. And it does not send anything: `DESIGNATED` is a
statement about what the record holds, not evidence that a notice arrived. The Cheyenne
paragraph supplies the distinctions worth recording, not a verdict about that case; nothing
here is quoted from, or stands for, a real filing.

The cost of the decision is one more party row and one more refusal on a path that used to
be a free-text field. The benefit is that the first question in a dispute — *who was
served, and on what basis?* — has an answer that was recorded before anybody needed it.
