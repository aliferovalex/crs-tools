## ADDED Requirements

### Requirement: New compound members can occupy vacated paths

CRS SHALL preserve a submitted companion bound to a verified whole target resource when another owner vacates its path. It SHALL classify this member as added to the target, independently of the old occupant's bytes.

#### Scenario: An existing path is reused by a different compound stream
- **WHEN** two owners exchange names and only the first adopts a new companion at the path vacated by the second
- **THEN** the submitted files include the new member and replay reconstructs the same ownership
- **AND** the preserved second stream keeps its version and its companion under the moved path after local advancement

#### Scenario: Both owners adopt new members
- **WHEN** both target bundles replace companions at vacated paths
- **THEN** both new members and both stream edits are represented in the review and the verified packet

#### Scenario: A stale edit lacks a target binding
- **WHEN** a modified former source has no verified new target binding
- **THEN** preparation refuses the competing local edit
