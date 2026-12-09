## ADDED Requirements

### Requirement: Extension preparation verifies embedded command streams

CRS SHALL prepare compiler-verified embedded command declarations and module streams for eligible own extension objects. CRS SHALL match the native command identity to its parent's repository feature map and verify the complete target CFE export.

#### Scenario: An existing owner receives an embedded command and module

- **WHEN** the compiled owner contains the declared command and its module stream
- **THEN** the packet includes the command identity and the stream under the owning object with the correct native stream key

#### Scenario: An existing embedded command receives a BSL-only edit

- **WHEN** the compiled owner declaration is unchanged and the command module changes
- **THEN** the packet preserves the owner body's version and verifies the updated module and its native companions

#### Scenario: An owner with an embedded command is created or removed

- **WHEN** a whole branch is created or removed together with its embedded command
- **THEN** the packet accounts for the command and its module stream as part of the branch's owner

#### Scenario: A retained object still references a removed embedded command

- **WHEN** a command is removed while a verified form or command interface retains a reference to it
- **THEN** preparation refuses to produce a usable packet
