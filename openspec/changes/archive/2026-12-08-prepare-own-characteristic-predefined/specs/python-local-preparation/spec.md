## ADDED Requirements

### Requirement: Prepare predefined data of an own characteristic types chart

CRS SHALL prepare the complete `Ext/Predefined.xml` of an own characteristic
types chart in a CFE, using the stock CF encoder when the CFE compiler omits
the change. It SHALL verify the owner, item identities and the target export,
including item value types. Resources whose owner remains outside the verified
target or whose native content cannot be verified SHALL be rejected.

#### Scenario: An existing own chart gains or changes predefined items

- **WHEN** a complete `Predefined.xml` is added or edited for an existing own chart
- **THEN** the packet contains the verified resource for that chart and the reverse export matches the requested UUIDs and value types

#### Scenario: Predefined items are removed

- **WHEN** a complete export removes `Predefined.xml` from an existing own chart and retained references permit removal
- **THEN** the packet removes the stream for that chart and the reverse export has no `Predefined.xml` for it

#### Scenario: An own chart is created with predefined items

- **WHEN** the edited configuration registers an own chart with a complete `Predefined.xml`
- **THEN** the packet adds the chart and its verified stream with the changed root registration
