## ADDED Requirements

### Requirement: Tabular generated types of registered owners
For addressed and partial CF preparation the compiler input and source reader SHALL support direct section and row types of a stationary registered owner without its declaration when the section identity, version and native type are proven.

#### Scenario: Section and row refer to one owner
- **WHEN** a managed layout uses a tabular section and its row
- **THEN** preparation SHALL distinguish the generated type IDs and retain a single strong link to the registered owner
- **AND** removing one use SHALL keep the link while removing the final use SHALL retire it in the absence of other references

#### Scenario: Ambiguous or unverified section
- **WHEN** the feature is missing, the section identity is ambiguous, or a generated value ID is substituted for a type
- **THEN** preparation SHALL refuse the native shortcut and SHALL NOT use the type as evidence for field access
