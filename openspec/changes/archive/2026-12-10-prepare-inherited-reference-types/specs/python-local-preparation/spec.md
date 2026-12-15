## ADDED Requirements

### Requirement: Preserve inherited reference types of newly adopted inline fields

CRS SHALL preserve the whole native Type pattern of a newly adopted inline field when the extension inherits its Type from the verified main CF. A temporary compiler projection MAY omit reference alternatives, but CRS SHALL compare the other native data and verify the whole resulting CFE by reverse export.

#### Scenario: An adopted field references a catalog that exists in the main configuration

- **WHEN** a new adopted attribute or column inherits a reference type without a local Type override
- **THEN** its native Type retains the original main TypeId and all composite alternatives in order
- **AND** preparation does not add the referenced catalog to the extension package
