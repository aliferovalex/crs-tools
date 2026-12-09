## ADDED Requirements

### Requirement: Extension CFE preparation packages own constants and functional options

For complete CFE exports that compile and export faithfully, preparation SHALL support creation and removal of own constants, functional options and option parameters. It SHALL verify edits to Location, Content, PrivilegedGetMode and Use against the native identities and ordered fields. Preparation SHALL preserve unrelated relations and reject removal with retained incoming references.

#### Scenario: An extension creates a constant, option and parameter

- **GIVEN** a complete target adds a constant, an option that uses it and a parameter with a verified Use target
- **WHEN** ibcmd-rs compiles all declarations into the extension
- **THEN** the packet includes the root registrations, exact object bodies and verified dependency links

#### Scenario: An option changes its storage and configured objects

- **GIVEN** an existing option and parameter use verified configuration objects
- **WHEN** the target changes the option storage, content and privilege mode and edits the parameter's Use list
- **THEN** the packet sends the verified native changes and preserves the unrelated relations
- **AND** the old storage object may be removed in the same packet when the final graph has no incoming references to it

#### Scenario: An existing extension constant changes to a reference type

- **GIVEN** a bound CFE has an own constant with a primitive type and a verified target object type
- **WHEN** ibcmd-rs compiles a whole declaration with the new reference type
- **THEN** the packet uses the verified native Type pattern and links its owner in the graph
- **AND** the remaining native body and unchanged streams retain their contents
