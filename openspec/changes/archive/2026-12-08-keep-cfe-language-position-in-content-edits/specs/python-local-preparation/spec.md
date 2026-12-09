## ADDED Requirements

### Requirement: Preserve the effective CFE language position in content edits

CRS SHALL derive a written existing CFE language's position from the verified root registration, including content-only edits after an earlier requested-only reorder.

#### Scenario: An existing language is edited independently of the root

- **WHEN** a whole language declaration changes and the pinned root has a different position from the language's source descriptor
- **THEN** the packet SHALL write the language at the position specified by the verified root
- **AND** CRS SHALL preserve the exact source position and native version tokens in the precondition
- **AND** the package SHALL verify the position as part of readback without writing the root solely to obtain its order
