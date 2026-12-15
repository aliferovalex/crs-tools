## ADDED Requirements

### Requirement: Compile first adoption of common attributes and characteristic charts from XML

CRS SHALL prepare first adoption of a common attribute or characteristic
chart from complete extension XML when a supplied main CF verifies its
provider. The resulting declaration SHALL preserve the requested UUID
and adoption binding and use verified added types and controls.

#### Scenario: An adopted owner is first registered

- **WHEN** the main CF confirms the provider class, UUID and name
- **THEN** CRS registers the new adoption with the inherited type state
- **AND** an explicit supported Type extension is compiled and verified

#### Scenario: A controlled value differs from the main configuration

- **WHEN** a checked type or common attribute separation control differs
  from the verified main provider
- **THEN** CRS refuses to publish the prepared package

#### Scenario: An unlimited string would become a composite common attribute type

- **WHEN** first adoption of a common attribute with an unlimited string
  type in the main configuration requests an additional reference type
- **THEN** CRS rejects the unsupported compound type during preparation
