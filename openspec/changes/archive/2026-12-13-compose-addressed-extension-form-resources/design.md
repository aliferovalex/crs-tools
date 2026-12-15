## Context

A managed form stores a layout and optional module in one stream. Addressed CFE assembly handles this stream when inferred from a changed predefined value but misses it in explicit multi-resource submissions. Main configuration assembly already retains omitted modules.

## Decisions

Use the existing pinned CFE scope, read source and target dependencies, preserve omitted members of the form stream and require its existing registration. Keep the dedicated single-form route. Run the existing full CFE form relation checks on explicit writes as well as automatically rebound records. A reference-only change may be omitted only after whole-file projection proof and an exact native delta. Keep an actual companion edit even if its layout is projected.

When a changed BSL slot and a changed named value share one stream and the layout XML is retained, verify the expected UUID substitutions first and compare the resulting native bytes to the compiled stream with the existing module-only verifier. Use the same rule for full and addressed preparation. A module edit alone does not authorize any native reference change.

## Risks

A partial submission could falsely clear a module or permit a wrong owner or stale relation. Require source stream hashes, canonical ownership, a complete record binding and proof of original dependencies before publication. Exercise invalid evidence locally. Leave adoption and form creation to their existing routes.
