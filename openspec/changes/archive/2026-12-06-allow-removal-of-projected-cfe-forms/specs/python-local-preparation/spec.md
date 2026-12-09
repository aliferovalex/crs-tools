## ADDED Requirements

### Requirement: Remove projected source forms through the extension lifecycle

CRS SHALL allow preparing removal of an extension form whose source XML was recovered through a verified native projection. CRS SHALL determine removal using the complete target declaration inventory, preserve retained records, and apply the existing incoming-reference checks.

#### Scenario: An extension form with measured implicit panels is removed

- **WHEN** the complete target XML removes the form registration and its UUID
- **THEN** the CFE preparation uses the source projection to read the original form
- **AND** the resulting native delta removes the original body and form stream
- **AND** the original stream is not restored into the resulting CFE
