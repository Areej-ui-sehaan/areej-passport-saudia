# 65 — A returned file is a claim about a packet, not a decision about a case

Delivery Plan §01 asks the first customer to show *a returned handover file* beside the
commissioning register. The register (ADR 64) is the customer's own record of what they
did. A returned file is the mirror image: it comes from the party that could accept or
refuse, it arrives after a packet has been sealed and dispatched, and it speaks *about*
that packet. Everything that goes wrong with such a file goes wrong in the same way — it
gets read as if it were the decision, or attached to a packet it never answered. Five
decisions keep the filing honest.

**The file has to identify its packet, and the packet it identifies has to be ours.**
A sealed packet has a digest (`submissions.manifest_digest`), and a returned manifest
must state the digest it answers. Without one the filing is refused
(`RETURNED_PACKET_UNIDENTIFIED`), because a file that does not say which packet it
answers cannot show that anything was reviewed. With a different one it is refused with
both digests named (`RETURNED_FOR_ANOTHER_PACKET`) — the cheaper default, attaching the
answer to whatever submission the caller happened to name, is how one packet's refusal
ends up filed against another packet's acceptance.

**Re-attaching our own packet is not a return.** The obvious way to fake a return is to
hand back the manifest the product itself produced, marked `accepted`. The check is
therefore on the bytes, not on the filename: every rendering this product can emit —
canonical JSON, `json.dumps` with sorted keys, the indented export — is digested and
compared, and a match is refused with `RETURNED_FILE_IS_THE_OUTBOUND_PACKET` naming the
rendering it matched. Comparing only the stored digest would have missed the two exports
a customer actually receives.

**The recorder cannot be the issuer.** The issuer must resolve to an organisation and
must not be the organisation that sent the packet (`RETURNED_ISSUER_IS_THE_SUBMITTER`).
A contractor cannot return its own submission and present it as the utility's answer;
equally, the *person* filing is recorded separately, because a contractor receiving the
utility's return may legitimately file it. Dispatch comes first: a return filed before
dispatch is `NOT_DISPATCHED`, since nothing was sent to answer.

**The claimed outcome is stored as a claim, beside a snapshot of what the register
held.** `accepted`, `accepted_with_queries`, `refused` and `no_decision_yet` are the
file's words. Filing writes no decision, no signature and no submission row, and every
answer carries `changes_status: false`. What the register held at that moment — the
reviewer receipt, the decisions, open and resolved questions — is snapshotted into the
same row, and the two are compared. Where they disagree the difference is listed with
the next action it implies: `RECORD_THE_DECISION` when the register is blank where the
file claims an outcome, `REVIEW_THE_CLAIM` when the register holds something else. The
snapshot is taken **after** any receipt the filing records, because a snapshot that
omits the receipt the same call just wrote would be a lie about our own record.

**A line naming something we never sent is kept and refused.** Each manifest line is
matched against the sealed inventory's artefact ids. An unknown reference is stored with
`state='REFUSED'` and counted (`RETURNED_ITEM_NOT_IN_PACKET`); a repeated one names the
earlier line (`RETURNED_ITEM_REPEATED`). Neither is dropped, and neither becomes a
question in a reviewer's name: a claim that an artefact was *queried* is reported as a
difference with `RAISE_A_QUESTION`, because a review question is a reviewer's act
(PR-14) and the product must not manufacture one from a file it merely received. The
word the file used (`rejected`, `declined`, `pending`) is kept beside the canonical
disposition, so the mapping is visible rather than a silent rewrite.

Two smaller consequences follow. The receipt stays its own fact: filing alone records no
receipt, and a supplied reference goes through `submissions.record_reviewer_receipt`
with its own refusals and terminal semantics. And a covering letter that cannot state a
digest is still filed — with `packet_verified: false` and the reason — because refusing
it would lose the letter, and pretending it proved its packet would be worse than an
unproved filing that says so.
