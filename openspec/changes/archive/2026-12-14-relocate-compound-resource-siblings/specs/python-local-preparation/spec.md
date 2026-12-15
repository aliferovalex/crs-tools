## ADDED Requirements

### Requirement: Preserve compound resource layout when its owner is renamed

For a stable stream key, owner identity and representation, CRS SHALL relocate verified companions using their relative path within the source and destination resource directories. The same layout rules SHALL govern matching and relocation.

#### Scenario: An existing Web service reference changes name
- **WHEN** a whole declaration and its registration rename a reference with an imported schema
- **THEN** the definition and its sibling imports follow the new owner path
- **AND** a complete unchanged bundle or a wholly omitted verified bundle retains its native content and version
- **AND** equivalent XML formatting on relocation does not by itself cause a stream update, while opaque import contents remain byte-exact

#### Scenario: A rename replaces an imported schema
- **WHEN** the renamed reference includes the whole definition and its new set of imports
- **THEN** the existing stream receives exactly the new bundle and obsolete paths are retired
- **AND** supplying a schema alone cannot authorize the replacement
