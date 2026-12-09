## ADDED Requirements

### Requirement: Prepare predefined data of an own calculation types chart

For an own calculation types chart whose declaration is readable, CRS SHALL
prepare the complete `Ext/Predefined.xml` in a CFE with verified predefined
identities and ordered base, leading and displaced relationships. It SHALL
recover these relationships from the native stream when the stock exporter
omits the resource.

#### Scenario: An existing chart gains or changes predefined calculation types

- **WHEN** a complete CFE export adds or changes the resource of an own calculation types chart
- **THEN** the packet contains the verified resource and the reverse export preserves all intended identities and relationships

#### Scenario: The calculation resource is removed

- **WHEN** a complete CFE export removes the resource and the retained references permit removal
- **THEN** the packet removes the stream and the reverse export has no `Predefined.xml` for the chart

#### Scenario: An unrelated module changes beside a recovered calculation resource

- **WHEN** a module changes and the full calculation resource remains unchanged
- **THEN** its packed native stream and version remain identical and the calculation resource stays outside the packet

#### Scenario: An own calculation types chart is created with predefined links

- **WHEN** a complete export registers a new chart with its `Predefined.xml` and supported declaration
- **THEN** the packet contains the new chart, its verified stream and its root registration
