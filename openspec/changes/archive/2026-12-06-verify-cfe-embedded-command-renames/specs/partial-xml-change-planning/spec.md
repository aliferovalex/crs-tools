## ADDED Requirements

### Requirement: Extension preparation verifies renamed embedded command modules

CRS SHALL verify embedded command renames using the original command and owner
identities and the complete exported target CFE. It SHALL reconcile both file
paths with the native module stream key before producing a packet.

#### Scenario: An embedded command is renamed with the same BSL

- **WHEN** a command retains its UUID and owner and the complete module text remains unchanged
- **THEN** the packet preserves the module stream version and records the intended declaration change

#### Scenario: An embedded command is renamed and its BSL is edited

- **WHEN** the command retains its UUID and owner and the BSL at its new path changes
- **THEN** the packet contains the updated declaration and module under the verified stream key
- **AND** retained native references still identify the same command

#### Scenario: An existing resource's exported selector follows a command rename

- **WHEN** an existing rights, command interface or managed form stream retains the command UUID and its bytes are unchanged
- **AND** projecting the verified source selector matches the whole target resource
- **THEN** preparation explains the XML change and preserves the stream version
