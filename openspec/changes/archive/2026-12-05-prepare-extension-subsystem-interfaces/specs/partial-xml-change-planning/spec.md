## ADDED Requirements

### Requirement: Extension CFE preparation packages own subsystem command interfaces

For complete CFE exports that compile and export faithfully, preparation SHALL bind an own subsystem's whole CommandInterface.xml to its registered native stream. It SHALL verify native command selectors and typed metadata links against the source and target CFE identities. It SHALL support creation, editing and removal of the stream with a new or retained subsystem and verify its graph alongside Content.

#### Scenario: An extension creates a subsystem branch with an interface

- **GIVEN** a complete target adds an own subsystem branch with a CommandInterface.xml naming existing command owners
- **WHEN** the compiled CFE includes the stream at the new owner's registered slot
- **THEN** the packet adds the stream with its exact owner and verified dependencies

#### Scenario: An existing subsystem changes command visibility

- **GIVEN** a bound CFE has an own subsystem with a command interface
- **WHEN** a whole CommandInterface.xml edit changes visibility and compiles faithfully
- **THEN** the packet contains the new command interface stream and retains the original subsystem body and other streams
- **AND** the command owner remains bound in the repository graph

#### Scenario: An existing subsystem loses its interface

- **GIVEN** the complete target removes the subsystem's CommandInterface.xml
- **WHEN** the compiled CFE also removes the native stream
- **THEN** the packet removes that stream and reconciles its graph links
- **AND** references still used by Content or another verified part of the subsystem remain
