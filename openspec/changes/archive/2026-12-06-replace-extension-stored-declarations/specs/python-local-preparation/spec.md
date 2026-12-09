## ADDED Requirements

### Requirement: Prepare same-name replacements of own stored CFE declarations

CRS SHALL treat a supported own stored CFE declaration with a new UUID at the same local name, class and owner as the creation of the new declaration and the removal of the retired declaration. Preparation SHALL verify the complete target CFE and the final registration by UUID.

#### Scenario: An existing common module is replaced under its current name

- **WHEN** a whole tree replaces the common module UUID at the same name
- **THEN** the packet removes the retired body and streams, writes the new body and streams and updates the root registration
- **AND** the packet's source preconditions still refer to the original snapshot

#### Scenario: An existing nested template is replaced

- **WHEN** a whole tree replaces a template UUID under the same verified owner and registered class
- **THEN** the packet removes the old template, writes the new template and resource and updates the owner's native registration

#### Scenario: A surviving object still refers to the retired UUID

- **WHEN** the verified final references retain the UUID of the replaced declaration
- **THEN** preparation refuses to publish a packet
