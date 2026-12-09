## ADDED Requirements

### Requirement: Prepare native module streams of an adopted CFE document

CRS SHALL use the native module stream routes for an adopted CFE document whose
base UUID binding has been verified. A supplied object or manager module SHALL
have its corresponding Extended state in the target declaration.

#### Scenario: An adopted document is created with both modules

- **WHEN** a verified native CFE and its complete export add an adopted document and its object and manager modules
- **THEN** the packet contains the document body and the two module streams with their packed versions
- **AND** the body retains the verified base UUID and both native Extended states

#### Scenario: The export supplies BSL without the module's Extended state

- **WHEN** a complete CFE export supplies an adopted document module without its Extended state
- **THEN** CRS rejects preparation before creating the packet

#### Scenario: The adoption and its modules are removed

- **WHEN** the document and its complete module bundle are absent from the target CFE export
- **THEN** the packet removes the extension document and its streams and updates the extension root registration
