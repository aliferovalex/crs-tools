## ADDED Requirements

### Requirement: Rebind predefined calculation links during addressed preparation

For a supported main configuration profile, addressed preparation SHALL
discover affected calculation links from the coherent metadata context and
version-pinned native resource reads.

#### Scenario: Only the provider file is submitted

- **WHEN** a provider name resolves to a new UUID and a retained calculation resource references its previous UUID
- **THEN** preparation includes the affected streams and checks the translated native pairs
- **AND** preparation derives unchanged resource XML from its verified source and preserves unrelated native streams

#### Scenario: Removing a referenced calculation item

- **WHEN** the provider removes a name still referenced in the final calculation resources
- **THEN** preparation refuses to produce a packet with the retired reference
- **AND** a valid submitted edit to the dependent resource may clear or replace that reference
