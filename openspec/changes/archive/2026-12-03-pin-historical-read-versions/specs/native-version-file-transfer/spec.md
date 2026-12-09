## ADDED Requirements

### Requirement: Verify historical CF version identity before publication

Historical CF export SHALL accept an optional expected committed version UUID and confirm the selected version's identity before publishing the new local file.

#### Scenario: A selected version number now identifies another revision

- **WHEN** the caller supplies an expected UUID and the target version number is absent or points to a different revision
- **THEN** the export returns `history_changed` without requesting an archive or creating the target file

#### Scenario: The version identity changes during transfer

- **WHEN** the selected version is replaced or removed during archive transfer or local compilation of the CF container
- **THEN** the export returns `history_changed` and leaves the target path uncreated
