## Context

Partial CF already preserves streams across name swaps. CFE detects only removed and added paths. In a two-command fixture, direct load followed by export gave wrong BSL with zero or two edits. With one edit, physical paths hid the actual native change.

## Decisions

Use verified command paths under a stable owner. When paths overlap, stage the existing compilation that temporarily removes exactly the moving module records. Test whether this yields the intended UUID bindings. Reject other intermediate deltas and require final reverse export, source and destination bindings, and checks of native bytes and versions. Compare moved modules against their own prior paths. Keep unrelated file and native change checks intact.

## Risks

A path can be both an old and a new location. Account for it once per side. If the compiler cannot produce a verified intermediate or final image, reject preparation.
