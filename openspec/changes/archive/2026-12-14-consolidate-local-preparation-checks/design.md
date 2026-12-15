## Hypothesis

Equivalent input properties can use a common check without changing valid output. A different packet, weaker rejection, stale buffer crossing an independent check or a lost resource limit disproves the hypothesis. Compare local fixtures against the pre-change code and retain explicit checks of races and malformed data.

## Decisions

Use frozen_bytes for immediate in-memory reads, frozen_file for paths handed off to consumers. Never cache an input across compiler execution, changes to the workspace or publication. Reuse an already verified target only for that selected file, preserving checks for unselected changes.

Group rules by the existing owner of the data. D01 covers raw module bytes, UTF-8 BOM and NUL. D19 covers adopted type expansion. D21, D26 and D39 cover XML preflight with the original input types and forbidden declarations. D30 covers the donor root. D36 and D45 cover predefined streams and dependent forms. D41–43 cover output separation and coherent CF inventory. D47 covers lists in the preparation review. D49 covers empty resources with companions. Preserve independent calls and route-specific evidence. Do not extend platform or metadata support in this change.

## Validation

Compare buffer reads and hashes for a selected declaration, reject incorrect inputs on the other paths, verify positive and negative boundaries of shared checks and run existing local preparation regressions. Real repositories are out of scope.
