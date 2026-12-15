## ADDED Requirements

### Requirement: Verified local buffers and shared preparation checks

CRS SHALL validate the bytes consumed by in-memory preparation against their manifest and SHALL share equivalent validation rules across preparation routes without changing rejection boundaries.

#### Scenario: Consume a selected declaration
- **WHEN** a selected target is read and verified in a preparation step
- **THEN** comparison and metadata parsing SHALL use the same verified bytes without a second digest of that buffer
- **AND** a separately read source or unselected target SHALL still be checked against its own snapshot

#### Scenario: Inconsistent input or later modification
- **WHEN** the returned buffer is inconsistent with its size or digest, or a required independent snapshot check detects a later change
- **THEN** preparation SHALL reject the change before publishing an invalid result

#### Scenario: Equivalent rules on different inputs
- **WHEN** routes check BSL, XML, adopted type expansion, donor identity, dependency evidence, output isolation, CF inventory, review lists or resource companions
- **THEN** each route SHALL use shared checks with its applicable policy and original failure diagnostics
- **AND** successful preparations SHALL preserve the packet content and scope
