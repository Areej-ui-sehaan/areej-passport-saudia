# 73 — A figure is not a market

Delivery Plan §03 begins with a number that would be very convenient:

> CBRE's December 2026 survey reports Mumbai as an expansion location for 83% of its surveyed
> operators and Chennai for 67%. These are stated intentions within a survey. They support an
> interview sequence. They cannot be converted into flush counts, market share or software
> spending.

Every commercial disaster starts like this. Eighty-three per cent is real, measured and
citable; the number of surveyed operators is unknown; the market size is a guess; the price is
invented; and the three multiplied together become a slide nobody argues with because nobody
can reproduce it. The delivery plan's answer is not to distrust the survey. It is to keep the
survey as what it is — a stated intention — and to do the arithmetic somewhere else, on inputs
that each say where they came from.

**The claim is a record with a surveyed base and a stated limit.** A claim that cannot say who
was asked is refused; a claim that cannot say what it does *not* support is refused. That
second requirement is the unusual one, and it is the whole point: a citation's value is the
boundary on it. Every read of the register returns `supports: ["an interview sequence"]`,
`is_a_count: false` and the limits the recorder stated, so an 83% can be quoted in a meeting
without quietly becoming a denominator.

**Conversion is refused by name, and the refusal is a product surface.** There is a route
whose only behaviour is to refuse: ask for flush counts and it answers
`INTENTION_IS_NOT_A_COUNT`; market share, `MARKET_SHARE_IS_NOT_DERIVED`; software spend,
`SPEND_ESTIMATE_IS_NOT_DERIVED`; a probability of purchase,
`PROBABILITY_IS_NOT_DERIVED`. A refusal that a caller can reach, with the claim and its base
in the payload, is a better teacher than a blank where the feature should be — and it makes
the boundary testable, which is the only way a boundary survives contact with a sales deck.

**The arithmetic lives in its own record, and every input names its source.** Accounts are
records with an interview or a register behind each one; `projects_per_account`,
`cases_per_project` and `reachable_share` each carry a `source_ref` and an `obtained_on` date.
An unsourced input is refused, and replacing one is a separate act that leaves the earlier
figure in the event log. The result is deliberately narrow: a **ceiling** and, if a conversion
is supplied, a downside — `is_a_ceiling: true`, `not_a_forecast: true`, `decides: false`, and
no market share, no spend and no probability anywhere in it. The tests assert that those words
are absent, because a field that exists will eventually be filled.

**The double count is structural, not editorial.** §03's warning — *do not count a developer
and its contractor twice* — is the one arithmetic error that inflates a list while looking
entirely correct. So an account can name the account it belongs to: a contractor on the
developer's own project is rolled up, excluded from the count and reported in
`accounts_rolled_up` with the reason. The number of accounts is derived from records, not
typed into a cell, so it cannot be nudged.

**The conclusion is left where it belongs.** §03 says that neither scenario supports funding a
full team in isolation, and that repeat programmes, paid integration work or an owner-level
licence must be identified before underwriting scale. That sentence is carried as
`before_underwriting_scale` — an instruction to the reader — not as a verdict the product
issues. The product can compute a ceiling from stated assumptions; whether a ceiling funds a
team is a judgement about cash, risk and time that no arithmetic of this kind can make, and
pretending otherwise is how a sizing model becomes a commitment.
