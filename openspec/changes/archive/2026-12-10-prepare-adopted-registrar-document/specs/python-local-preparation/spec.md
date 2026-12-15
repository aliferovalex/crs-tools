## ADDED Requirements

### Requirement: Prepare first adoption of a document with inherited register records

CRS SHALL verify the inherited RegisterRecords references against the allowed root collections of the main CF. CRS SHALL omit the verified list from the temporary main declaration and require an empty local native list in the adopted CFE. CRS SHALL preserve the main CF and verify the resulting CFE by reverse export.

#### Scenario: An adopted registrar document brings an inherited attribute and table

- **WHEN** a new adopted document references registers through RegisterRecords in its main CF
- **THEN** preparation can export the scoped document without reading the register records
- **AND** the CFE packet keeps only declared changes and the main document retains its links

#### Scenario: A registrar reference is invalid in the main root

- **WHEN** a reference in RegisterRecords does not belong to an allowed register collection
- **THEN** CRS refuses to publish a candidate
