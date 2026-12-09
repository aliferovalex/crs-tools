## ADDED Requirements

### Requirement: Preserve revision 6 repository tokens and compressed streams in the CF cache

CRS SHALL preserve revision 6 object and stream tokens in the verified cache state. The local CF service versions table SHALL use the same deterministic compiler UUID projection as addressed compilation. The repository token and the compiler UUID SHALL be kept distinct.

#### Scenario: Initialize and update a revision 6 cache

- **WHEN** a pinned repository archive or increment supplies a revision 6 external stream
- **THEN** CRS SHALL verify the stream token against SHA-1 of the original compressed bytes and store those exact bytes
- **AND** an incremental request SHALL use the full token and include only changed required streams
- **AND** a mismatch SHALL prevent publication of the candidate generation

#### Scenario: Verify an export against a revision 6 cache

- **WHEN** CRS verifies a full or partial XML export generated from the local cache
- **THEN** it SHALL compare the exported versions with the projected CF versions
- **AND** selected snapshots rebuilt from the same cache SHALL retain the full native tokens
