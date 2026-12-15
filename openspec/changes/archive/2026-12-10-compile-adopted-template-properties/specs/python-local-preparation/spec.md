## ADDED Requirements

### Requirement: Prepare common property edits in retained adopted templates

CRS SHALL prepare local synonym and comment changes to a retained adopted template when its declaration and binding are verified. It SHALL preserve the native adoption and all unrelated fields.

#### Scenario: An adopted template changes only its synonym or comment

- **WHEN** the verified target declaration edits common properties without changing the resource
- **THEN** the packet SHALL update the declaration and preserve the original packed stream and version

#### Scenario: An adopted template changes its declaration and resource together

- **WHEN** the verified declaration and its whole resource both change
- **THEN** a single packet SHALL contain the verified declaration and resource changes
