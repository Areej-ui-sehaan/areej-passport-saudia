"""PR-62: what an order covers is scoped on a building and a process too (§02).

Delivery Plan §02's second row is explicit about the dimensions a match needs:

> Match phase, building, process and point to the actual order. A campus name match
> cannot establish coverage for an extension.

The product already matched parcel, phase, point and stream, and refused a fuzzy match
(the exact-comparison discipline PR-56, PR-59 and PR-60 all keep). It could not record
*which building* or *which process* a document was about, so a consent for a campus and an
order for the cooling loop's flush met at the parcel and the check said they matched.

This module adds the two missing columns to the three records that need them:

* ``authority_profiles`` — the site's building and process, beside ``parcel_ref`` and
  ``phase``; the activity a document has to cover;
* ``instruments`` — the building and process the order itself states (a narrowing, left to
  the finding when blank, exactly as ``phase``/``point_ref``/``stream_category`` are);
* ``discovery_leads`` — the building and process a published lead was recorded against, so
  promotion compares all six subject dimensions rather than four.

Blank is never inherited in either direction: a blank on the order is reported as a
narrowing, and an order that names a building the profile does not name cannot be relied on
for that activity. Existing rows gain ``''`` and behave exactly as they did before.
"""

#: Columns added to tables that already exist.  ``TEXT NOT NULL DEFAULT ''`` so a database
#: created by an earlier release gains the column with a value and no behaviour change.
PR62_COLUMNS = {
    "authority_profiles": {
        "building_ref": "TEXT NOT NULL DEFAULT ''",
        "process_ref": "TEXT NOT NULL DEFAULT ''",
    },
    "instruments": {
        "building_ref": "TEXT NOT NULL DEFAULT ''",
        "process_ref": "TEXT NOT NULL DEFAULT ''",
    },
    "discovery_leads": {
        "building_ref": "TEXT NOT NULL DEFAULT ''",
        "process_ref": "TEXT NOT NULL DEFAULT ''",
    },
}
