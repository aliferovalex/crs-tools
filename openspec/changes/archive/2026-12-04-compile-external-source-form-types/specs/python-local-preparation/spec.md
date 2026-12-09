## ADDED Requirements

### Requirement: Prepare managed forms with external data source types

CRS SHALL preserve qualified external data source types in whole managed form XML. When stock compilation requires a TypeId, CRS SHALL use the generated identity verified for that qualified owner. CRS SHALL verify the result against the complete original XML and its native type dependencies.

#### Scenario: Compile a form referencing an external data source table

- **WHEN** a managed form attribute requests a named external data source type
- **THEN** temporary compilation may use the type UUID in place of its XML name
- **AND** the submitted form and its packet SHALL retain the canonical name and actual target dependency

#### Scenario: Recover a qualified external type on readback

- **WHEN** stock export emits a raw TypeId for an external metadata type in a managed form
- **THEN** CRS SHALL emit the qualified type name only after proving the UUID in the native form and the registered external type provider
