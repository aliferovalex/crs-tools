## ADDED Requirements

### Requirement: Prepare confirmed inherited catalog data from the main configuration

CRS SHALL accept a main configuration CF as the inherited field source for a
new adopted catalog whose native registration declares only its binding. It
SHALL confirm root collection membership, name and a supported native layout
and preserve the extension identity and generated types. It SHALL refuse
differences beyond the confirmed inherited fields.

#### Scenario: An adopted catalog and its dependent schema are prepared from XML and the main CF

- **WHEN** the current base CFE and complete target XML register a catalog without local forms or assignments and a dependent schema
- **AND** the supplied main CF contains the catalog at the declared binding and its native body differs only in the confirmed fields
- **THEN** the packet preserves the inherited native catalog values and verifies the schema dependency by the extension catalog UUID

#### Scenario: The main CF contains unverified differences

- **WHEN** the declared base catalog is absent from the root collection or has a different name, layout or fields outside the confirmed scope
- **THEN** preparation refuses to publish a packet
