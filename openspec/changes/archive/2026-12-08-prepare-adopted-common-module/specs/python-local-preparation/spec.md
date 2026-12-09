## ADDED Requirements

### Requirement: Prepare adopted common modules in CFE

CRS SHALL apply verified adoption and module state preparation to a CommonModule.
The Module property and native stream SHALL follow the CommonModule route.

#### Scenario: An extension adopts a common module and adds its own source

- **WHEN** complete CFE XML adds an adopted CommonModule with a Module Extended state and BSL
- **THEN** the packet registers the extension object, preserves the base module UUID and contains the active Module stream
- **AND** preparation verifies the resulting CFE against its complete target export

#### Scenario: A retained adopted common module loses its extended source

- **WHEN** the complete export removes the Module file and its Extended state
- **THEN** the packet removes the stream and state while retaining the adopted declaration and its base UUID
