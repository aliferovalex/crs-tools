## ADDED Requirements

### Requirement: Adopt an additional language in CFE

CRS SHALL prepare the adoption of an additional CFE language using the verified
native class, UUID binding to the main configuration and root registration.

#### Scenario: An extension adopts an additional language

- **WHEN** a whole CFE target adds an adopted language and preserves its inherited default language
- **THEN** the packet registers the adopted language and includes its verified body
- **AND** the inherited default language retains its identity and content version.

#### Scenario: An extension removes the additional adoption

- **WHEN** the complete target removes the additional adopted language
- **THEN** the packet retires it and updates the root's language collection
- **AND** any retained incoming reference prevents preparation.
