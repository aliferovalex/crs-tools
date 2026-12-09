## ADDED Requirements

### Requirement: Stable-UUID renames resolve existing role selectors

Complete XML preparation SHALL resolve verified existing Rights.xml object names and restriction field selectors after a stable-UUID rename, given an unambiguous binding and an unoccupied former name. CRS SHALL preserve explicit role edits and verify the assembled configuration by reverse export.

#### Scenario: An inline resource retains its identity with a new name

- **WHEN** a resource has the same UUID after renaming and Rights.xml retains its object path and restriction field name
- **THEN** compilation uses the new names and the unchanged role stream keeps its version

#### Scenario: A role condition changes alongside the rename

- **WHEN** the role also contains an explicit change to a restriction condition
- **THEN** the packet includes the edited role stream with the intended condition and the same verified field UUID

### Requirement: Confirmed role selector projections advance the XML baseline

On confirmed baseline advancement, CRS SHALL record the verified effective Rights.xml and apply its projected paths to working files under the existing checksum conflict checks.

#### Scenario: The workspace keeps its submitted Rights.xml until confirmation

- **WHEN** the compiled packet contains a role selector projection and the work has not been confirmed
- **THEN** preparation leaves the original working file intact
