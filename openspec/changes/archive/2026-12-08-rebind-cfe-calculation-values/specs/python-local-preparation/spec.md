## ADDED Requirements

### Requirement: Rebind predefined calculation links in an extension

For a supported extension profile, CRS SHALL resolve links to predefined
calculation items using the verified plan and item identities.

#### Scenario: An existing provider name receives a new UUID

- **WHEN** an unchanged calculation resource references a predefined item whose name now resolves to a new UUID
- **THEN** the packet includes the provider and affected calculation resources
- **AND** the calculated links preserve order and use the new UUID only for the affected plan and item pair

#### Scenario: An unchanged resource references a deleted item

- **WHEN** a provider removes an item still referenced by an unchanged calculation resource
- **THEN** preparation refuses to produce a packet with the retired reference
