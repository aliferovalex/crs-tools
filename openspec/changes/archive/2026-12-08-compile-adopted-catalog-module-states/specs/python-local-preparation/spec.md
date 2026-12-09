## ADDED Requirements

### Requirement: Prepare module states for adopted CFE catalogs

CRS SHALL apply the verified adopted-object module state mechanism to catalogs.

#### Scenario: An adopted catalog receives its object and manager modules

- **WHEN** complete CFE XML adds an adopted catalog with the Extended states and BSL for both modules
- **THEN** the packet preserves the base catalog UUID and contains both active module streams
- **AND** compilation verifies the final CFE against its complete target export

#### Scenario: A retained adopted catalog loses a module

- **WHEN** the complete export removes a catalog module and its Extended state
- **THEN** the packet removes the corresponding stream and state while retaining the other module version
