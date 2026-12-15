## ADDED Requirements

### Requirement: Compile retained adopted schema templates against verified metadata

CRS SHALL prepare whole Data Composition Schema overrides of retained adopted templates using ibcmd-rs and the metadata declarations of the corresponding source or target revision. It SHALL preserve the adoption binding and reconcile the native dependencies in the ordinary package.

#### Scenario: An adopted schema changes a parameter type

- **WHEN** a schema override adds, replaces or clears a metadata type
- **THEN** CRS SHALL verify the complete compiled stream and its dependency changes
- **AND** an edit to existing override contents SHALL retain the complete native declaration

#### Scenario: A schema references a new object in the same package

- **WHEN** the target adds a referenced metadata provider and edits the schema together
- **THEN** CRS SHALL use the provider declaration and registration from the compiled target
- **AND** a single package SHALL contain the verified provider and schema changes

#### Scenario: An updated schema releases a provider removed in the same package

- **WHEN** the target removes a provider and edits the schema to use a retained provider
- **THEN** the packet SHALL include the provider removal and the new schema stream
- **AND** the assembled schema dependencies SHALL exclude the deleted provider
