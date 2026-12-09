## ADDED Requirements

### Requirement: Rebind predefined calculation links from a complete CF baseline

When a complete configuration export changes a predefined calculation item
UUID, CRS SHALL resolve links by the verified plan and item identities.

#### Scenario: An unchanged plan references a replaced item

- **WHEN** a provider name resolves to a new UUID in the target export
- **THEN** preparation recompiles both the changed provider and affected dependent resource streams
- **AND** preparation verifies the translated table pairs, preserves unrelated native records and verifies the whole export

#### Scenario: An unchanged plan references a deleted item

- **WHEN** the provider removes a name still referenced in the target export
- **THEN** preparation rejects the change before producing a package
