## ADDED Requirements

### Requirement: Addressed extension references with stable predefined identities
Addressed preparation SHALL accept a complete consumer resource that already uses the new name of a retained predefined identity. It SHALL use the same verified name projection as full preparation, preserve the submitted diff and exclude a name-only change from the native write set and capture plan. It SHALL report the actual affected owners before capture.

#### Scenario: Supplied consumer follows the new name
- **WHEN** a provider is renamed at item level and the complete consumer differs only at verified references to that retained value
- **THEN** the packet and capture plan include only the provider and review identifies the name-only file change

#### Scenario: The consumer has another edit
- **WHEN** a consumer or one of its companion files also carries a substantive edit
- **THEN** the consumer stream is still required and is verified against the effective target

#### Scenario: Missing proof for an omitted write
- **WHEN** projection evidence is inconsistent or the native delta omits a required write
- **THEN** preparation refuses to publish a packet
