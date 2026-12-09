## Context

The compiler can write ordered repeated language entries in a minimal owner declaration. Transplanting those compiled fields into the original six KA owner bodies reproduced the entire edited XML, including the unchanged dependencies and child collections.

## Decisions

- Select the reduced route only when a whole declaration has a presentation change with a repeated language on either side and all other XML content is equivalent. Keep ordinary compilation for other changes.
- Build the compiler input with a verified configuration root, the owner identity, its presentations and simple scalar properties. Keep original owner bytes outside the fields changed by the submitted XML.
- Verify all presentation values in the compiler output. Continue independent whole-XML readback and replay the exact native transplant when binding partial artifacts. Preserve existing reference and version checks.
- Verify root-owned updates against the frozen parent's native body version and registration. The parent's unrelated external streams do not participate in this proof.
