## ADDED Requirements

### Requirement: Prepare common picture references in retained adopted graphical templates

CRS SHALL prepare edits to verified common picture references in a retained adopted graphical template. It SHALL provide the complete picture resource as dependency context and verify the resulting native reference against the registered provider.

#### Scenario: An adopted graphical decoration adds a reference to a registered common picture

- **WHEN** the requested decoration names a registered common picture of the extension
- **THEN** the packet SHALL add the verified picture relation and change the graphical stream
- **AND** the declaration and native stream of the unchanged common picture SHALL be preserved

#### Scenario: An adopted graphical decoration clears a common picture reference

- **WHEN** the whole submitted graphical resource clears its common picture reference
- **THEN** the packet SHALL remove the verified relation and retain the unchanged picture records
