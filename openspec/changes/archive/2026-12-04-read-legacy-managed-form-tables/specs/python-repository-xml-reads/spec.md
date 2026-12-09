## ADDED Requirements

### Requirement: Read verified legacy layout tables and columns

CRS SHALL recover a whole managed form with a measured legacy native table layout while preserving the original native input and its bindings.

#### Scenario: An older Designer table is omitted by the stock exporter

- **WHEN** a managed form contains a supported older table and its complete nested layout can be verified
- **THEN** the whole Form.xml contains the table and its ordered column identities, and is suitable for whole-file change preparation

#### Scenario: A table contains a property or structure that cannot be verified

- **WHEN** the projection cannot verify the table layout or produces unresolved binding paths
- **THEN** CRS SHALL NOT claim that projection is a verified whole form
