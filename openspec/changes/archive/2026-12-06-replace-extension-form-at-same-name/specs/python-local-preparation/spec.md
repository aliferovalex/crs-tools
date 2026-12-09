## ADDED Requirements

### Requirement: Replace an own extension form at the same name

CRS SHALL prepare replacing an own extension form with a new UUID at the same verified name and owner. CRS SHALL verify the final target XML and represent the old and new identities as deletion and creation. It SHALL preserve the normal incoming-reference checks.

#### Scenario: An existing default form is replaced at the same name

- **WHEN** the declared default form name stays the same and its UUID changes
- **THEN** the packet removes the old body and stream and creates the new form with its own stream
- **AND** the owner registration and default-form slot point to the new UUID
- **AND** any unsupported retained relation to the old identity prevents packet preparation

#### Scenario: Another existing form is renamed in the same package

- **WHEN** a whole CFE target both replaces a form and renames a different verified existing form
- **THEN** the final reference resolver accepts the verified old and new names for the renamed UUID
- **AND** the compiled packet includes both lifecycle changes without weakening the identity checks of other objects
