## ADDED Requirements

### Requirement: Extension rename service path projection
The extension packet builder SHALL apply the shared configuration rename projection to populated service paths, checking the source identity and retaining the original archive for comparison.

#### Scenario: An existing owner or descendant is written
- **WHEN** a CFE declaration keeps its UUID and changes its name
- **THEN** its written metadata and any separately written descendant carry the projected service path when available
- **AND** a changed service path is included in verification and checked against the packet
- **AND** an empty source path remains empty and an unrelated or ambiguous path is rejected

#### Scenario: Retained and new children
- **WHEN** a parent is renamed and an existing child is retained or a new child is registered
- **THEN** the retained child is not written or captured solely for the inherited path
- **AND** a new child's service path is constructed from the projected parent when the parent path is present
