## ADDED Requirements

### Requirement: Scope independent alternate type exports

Local CF preparation SHALL restrict an independent alternate type export to the service records, projected root and required declarations when the native type and source version bindings establish that scope. Recovery SHALL preserve the compiler-rendered type, owner identity and original index versions.

#### Scenario: An alternate fill type has independent native arms
- **WHEN** the owner has been recovered and the alternate type is proven independent of unrelated declarations
- **THEN** the alternate compiler image excludes unrelated owners and streams
- **AND** the assembled XML and prepared object content agree with the full-context result

#### Scenario: Narrow context cannot prove a type
- **WHEN** a type may require other providers or the narrow projection cannot establish the expected output
- **THEN** recovery retains the full declaration context and all existing identity and output checks

#### Scenario: An export needs complete declaration context
- **WHEN** a managed form or a native declaration is recovered against the original owner inventory
- **THEN** the temporary projection retains the owner declarations, selected replacements and their source version stamps
- **AND** unrelated external streams and their stamps are omitted without changing the source CF
