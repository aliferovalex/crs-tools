## ADDED Requirements

### Requirement: Read a retained adopted template from addressed snapshots

CRS SHALL export the whole XML declaration and any selected resource of a retained adopted extension template from verified repository snapshots, including known companion files. CRS SHALL verify the template's native parent registration and use the extension compatibility and resolved declaration context from the same repository version.

#### Scenario: An adopted template has a local override

- **WHEN** addressed snapshots provide the selected template, its registered owners and required declaration context
- **THEN** the complete XML declaration and resource SHALL be exported with ownership matching the selected UUID

#### Scenario: An adopted template inherits its resource

- **WHEN** the verified native template has an inherited resource state and no local stream
- **THEN** the addressed export SHALL contain the declaration without inventing a local resource
