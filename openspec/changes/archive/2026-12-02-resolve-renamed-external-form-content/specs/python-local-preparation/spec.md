## ADDED Requirements

### Requirement: Resolve final names of external managed forms in subsystem content

CRS SHALL bind explicit Subsystem Content references to final names of existing external table or cube managed forms renamed in the same partial package. The source and final registrations SHALL be verified against the same object UUID.

#### Scenario: Refer to renamed external forms

- **WHEN** a whole subsystem declaration contains the qualified new names of renamed external managed forms, including forms that share a short name across owners
- **THEN** the packet contains the same form UUIDs and the native subsystem links match the submitted reference positions
- **AND** reverse export and baseline promotion preserve the target names
