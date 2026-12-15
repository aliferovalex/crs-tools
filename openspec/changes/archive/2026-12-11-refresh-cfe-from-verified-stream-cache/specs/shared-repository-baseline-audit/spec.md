## ADDED Requirements

### Requirement: Refresh a native CFE baseline from a verified packed stream cache

The CLI SHALL refresh a complete native CFE at an independently pinned revision 6 target. It SHALL accept a same-root compatible CFE template and optionally a native archive verified against that CFE. It SHALL assemble target bodies with the exact packed streams verified by the target's full tokens, validate the resulting CFE, and publish it to a new local file only after rechecking the target revision.

#### Scenario: An older cache contains some of the target streams

- **WHEN** a caller refreshes a CFE using another repository's cache and matching streams
- **THEN** the CLI reads target bodies and only the streams without a verified local match
- **AND** the assembled CFE preserves the target inventory and packed stream hashes.

#### Scenario: The template belongs to a different configuration root or format

- **WHEN** the template's root or CFE storage format differs from the supported target format
- **THEN** refresh fails without publishing the output file.
