## ADDED Requirements

### Requirement: Prepare creation of a verified adopted CFE document

CRS SHALL prepare an adopted document from verified native extension records
when the declaration, compiled body and root registration agree.

#### Scenario: An extension adopts a document from its base configuration

- **WHEN** a new document is marked as adopted and its compiled CFE body binds it to the base document UUID from XML
- **THEN** the packet creates the extension document under its distinct UUID and updates the CFE root registration
- **AND** the body retains the base document UUID as an adoption binding
- **AND** the plan uses the verified repository dependencies of the extension document

#### Scenario: The adoption binding is missing or inconsistent

- **WHEN** the declared adoption does not match the compiled body or aliases a local CFE identity
- **THEN** CRS rejects the preparation before any repository write
