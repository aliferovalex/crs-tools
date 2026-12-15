## Context

The existing form substitution path proves button identity, panel, action and owner for retained names. A regular layout edit can instead create or retire a typed slot. A UUID scan alone cannot explain this change.

## Decisions

Reuse typed slot matching for both XML snapshots with their respective compiled identities. Resolve inline commands to their stored owners. Only verified selectors can explain an additional reference delta. Remove a weak edge only when the last use disappears. Keep unrelated edges and let the existing type reconciler determine strong links. Leave unchanged XML and adopted form rules in place.

On creation the source set is empty. The compiled selector proves the owner edge and, for an inline command, the feature identity. Only these proven feature IDs can explain remaining links in the creation check.

## Risks

A UUID in unrelated data, an unknown action or a missing original owner edge cannot serve as proof. Verify rejected cases alongside positive packet checks. If an action cannot round-trip, fail compilation.
