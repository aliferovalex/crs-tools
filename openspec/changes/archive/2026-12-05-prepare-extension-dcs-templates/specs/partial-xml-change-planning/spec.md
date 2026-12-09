## ADDED Requirements

### Requirement: Extension CFE preparation packages verified data composition schemas

Extension CFE preparation SHALL prepare creation, content changes and deletion of own common and owned data composition schema templates. It SHALL prove configured XML types against native stream identifiers, resolve references through the compiled metadata graph, and preserve unrelated relations. If a changed schema's observed source dependency is absent from the source descriptor, preparation SHALL stop.

#### Scenario: An extension creates or changes a schema using an extension catalog type

- **GIVEN** ibcmd-rs verifies complete CFE source and target XML for the templates
- **WHEN** a schema gains or loses a parameter of the catalog reference type
- **THEN** the packet incorporates the verified generated type and the corresponding relation change
- **AND** the catalog and other unrelated records retain their versions

#### Scenario: An extension removes schema templates

- **GIVEN** a common schema and an owned schema refer to a retained catalog
- **WHEN** the target removes both template declarations, their assets and registrations
- **THEN** the packet removes the schema records and streams and preserves the catalog
