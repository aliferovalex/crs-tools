## ADDED Requirements

### Requirement: Extension CFE preparation packages own defined types and session parameters

For complete CFE exports that compile and export faithfully, preparation SHALL support creation and removal of own defined types and session parameters and their verified Type changes. It SHALL preserve the generated identities of existing defined types and verify links from all submitted declarations to their type owners.

#### Scenario: An extension creates a type and its users in the same packet

- **GIVEN** a complete target adds a defined type, a constant and a session parameter typed with that definition
- **WHEN** ibcmd-rs compiles and exports the declarations
- **THEN** the packet includes the root registrations, exact native TypeIds and dependency links

#### Scenario: An existing defined type changes its type pattern

- **GIVEN** existing declarations reference the defined type's generated TypeId
- **WHEN** a whole declaration changes its underlying Type and preserves its generated identities
- **THEN** the packet changes that type pattern with its verified relations
- **AND** unchanged dependent declarations and their streams retain their contents

#### Scenario: A defined type is removed after retyping its users

- **GIVEN** a constant and a session parameter use an own defined type
- **WHEN** both switch to another verified type and the defined type is removed
- **THEN** the packet removes the type and updates the users' links
- **AND** a retained incoming reference prevents the removal
