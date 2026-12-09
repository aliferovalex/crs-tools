## ADDED Requirements

### Requirement: Preserve verified fields of additional indexes on metadata rename

Complete CF preparation SHALL project the new name of a retained index
selector only when the native index row, table and field group confirm
the source identity. CRS SHALL preserve the stream and its version
when the change affects only a referenced name.

#### Scenario: An index is edited with a dimension rename

- **WHEN** a whole index resource retains the former name of a dimension whose UUID is unchanged
- **THEN** preparation uses the current name and verifies the independent index edit
