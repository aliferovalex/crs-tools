## ADDED Requirements

### Requirement: Native type binding for metadata declarations
Addressed and partial CF preparation SHALL bind supported generated type references in metadata declarations from verified stationary root members when owner XML is unavailable.

#### Scenario: An inline type changes
- **WHEN** a whole declaration adds or replaces a type of a registered owner with an unavailable declaration
- **THEN** preparation SHALL verify its generated category and identity, require the matching native type and readable inverse, and preserve the weak dependency without writing that owner
- **AND** removing the final use SHALL retire its verified dependency while retaining unrelated links

#### Scenario: Insufficient type evidence
- **WHEN** the binding is stale, ambiguous, unsupported or differs from the native type
- **THEN** preparation SHALL refuse the shortcut and SHALL NOT use a bare unverified type identifier to omit a dependency
