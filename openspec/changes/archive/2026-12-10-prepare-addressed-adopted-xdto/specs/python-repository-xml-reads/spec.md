## ADDED Requirements

### Requirement: Read an adopted XDTO over addressed extension snapshots

CRS SHALL export the declaration and any selected local schema of a verified
adopted XDTO from a scoped extension image. It SHALL verify native membership
and schema presence and preserve the complete selected stream.

#### Scenario: The caller requests declaration only

- **WHEN** an adopted package is read with declaration-only scope
- **THEN** CRS returns the verified declaration without downloading schema content
