## ADDED Requirements

### Requirement: Stored partial XML preparation preserves verified inline command identities in companion XML

Stored partial XML preparation SHALL project retained Command paths in existing Rights.xml and command interface files when the source native owner collection and resource stream prove the referenced command UUID and the target retains that UUID.

#### Scenario: An inline command keeps its identity

- **WHEN** a caller renames an inline command with an unchanged UUID
- **THEN** the effective readable selectors use its final path and unchanged native companion streams and versions are retained

#### Scenario: The caller edits a companion beside the rename

- **WHEN** the caller also changes a role right or an interface value or explicitly selects a different command
- **THEN** the complete companion XML compiles with the intended change and the verified retained selectors
