## ADDED Requirements

### Requirement: Stored partial XML preparation follows verified WebService operation renames in role rights

Stored partial XML preparation SHALL project a WebService operation selector in Rights.xml when the WebService declaration, its native Operation collection and the retained rights stream prove the same operation UUID before and after the rename.

#### Scenario: An operation keeps its identity

- **WHEN** a caller renames a WebService operation without changing its UUID
- **THEN** the readable role path reflects the new operation name and any new WebService name
- **AND** unchanged rights retain their native stream and version

#### Scenario: The caller edits the role alongside the rename

- **WHEN** the caller submits other rights changes or explicitly selects another operation
- **THEN** preparation preserves the independent change and compiles the complete updated Rights.xml
