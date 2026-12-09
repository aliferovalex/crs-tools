## ADDED Requirements

### Requirement: Rebind predefined value references in retained CFE forms

For a supported extension profile, CRS SHALL rebind a retained managed
form that refers to a same-name predefined item with a replaced UUID.

#### Scenario: An unchanged form names an updated predefined item

- **WHEN** a provider changes an existing item's UUID while keeping its name and reference type
- **THEN** preparation recompiles the affected form stream and includes it with the provider stream
- **AND** preparation verifies the exact native value substitutions, unchanged form XML and module, and the final lookups

#### Scenario: An unchanged form names a removed item

- **WHEN** the provider removes a name still referenced by an unchanged form
- **THEN** preparation rejects the unresolved reference before producing a packet
