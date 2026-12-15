## Context

Partial CF resolution already filters compound candidates by ancestor directory before applying the full resource rules. The same canonical paths, resource keys and codec rules drive addressed and sparse preparation. The existing nested loops are costly even for unowned declarations. Declaration discovery also repeats across empty-file filtering, lifecycle and retargeting.

## Decisions

Use exact primary and binary paths plus directory lookups for companions. Keep all candidates, including duplicates, and use the existing matcher as authority. Preserve target precedence and the union of requested source and target keys. Include sibling files for web services and retain the format-specific restrictions on template files.

Reuse parsed results only within one immutable source and working snapshot. Keep separate mappings when a caller adds inherited or removed declarations. A changed input set must not reuse incorrect results. Never carry cached results across the final scan or packet review. Do not retain complete resource payloads for indexing.

CFE preparation retains its own full-input contract. No replacement of compiler, validation or repository checks is intended.

## Verification

Compare complete plans against an exhaustive reference including aliases, collisions, source-only paths, changed formats, unsupported paths and new files. Count candidate checks at different sizes and measure a fixed workload. Compare declaration reads and exercise real preparation, promotion and rejection of changed files.
