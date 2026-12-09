## ADDED Requirements

### Requirement: Compile adopted document module states from complete CFE XML

CRS SHALL prepare the verified ObjectModule and ManagerModule Extended states
from complete CFE XML when the compiler supports the declaration and module
streams but cannot encode those two states.

#### Scenario: An adopted document receives its object and manager modules

- **WHEN** the complete XML declares Extended states and BSL for both modules
- **THEN** the packet contains both modules and retains both native states and the verified base UUID
- **AND** preparation verifies the complete target against the final CFE

#### Scenario: A retained adopted document loses a module state

- **WHEN** the complete export removes a module and its Extended state
- **THEN** the packet removes the stream and updates the document's native states without changing the base UUID
