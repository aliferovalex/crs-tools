## ADDED Requirements

### Requirement: Edit adopted inline fields of a retained register

CRS SHALL prepare additions and removals of inherited inline register fields in the verified native layout when the register retains its UUID and main-configuration binding. CRS SHALL validate the final feature list and preserve retained field rows and unrelated resource streams.

#### Scenario: An existing adopted register adds or removes adopted fields

- **WHEN** a whole declaration changes its set of adopted dimensions, resources or attributes
- **THEN** the packet contains the target embedded records and feature UUIDs
- **AND** unchanged adopted rows, owner properties and module streams are preserved
- **AND** the additional adoption bindings match the whole target declaration

#### Scenario: A removed field is still referenced

- **WHEN** a removed field UUID remains referenced by a retained native object or resource
- **THEN** preparation refuses to produce a committable packet.
