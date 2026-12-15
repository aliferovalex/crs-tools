## ADDED Requirements

### Requirement: Verify TypeIds added when first adopting an inline field

CRS SHALL verify each reference TypeId in ExtendValue against the target CFE, a known built-in type, or a registered type provider in the verified main CF. A reference owned by the main configuration SHALL remain outside the CFE packet graph.

#### Scenario: An extension adds a type owned by the main configuration

- **WHEN** a new adopted field extends its Type with a TypeId from a registered main CF catalog
- **THEN** the packet preserves the TypeId and does not add the provider to the CFE graph

#### Scenario: The added TypeId is unknown

- **WHEN** ExtendValue contains a TypeId that cannot be verified in the target CFE, built-in types or main CF
- **THEN** preparation refuses to publish a candidate
