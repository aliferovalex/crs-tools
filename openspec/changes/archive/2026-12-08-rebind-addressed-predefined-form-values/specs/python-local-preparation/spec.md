## ADDED Requirements

### Requirement: Rebind predefined value references in unsubmitted addressed forms

For a supported main configuration profile, addressed preparation SHALL
discover affected unchanged managed forms from version-pinned native
sources and verified whole XML.

#### Scenario: An unchanged form refers to a replaced item

- **WHEN** a provider name resolves to a new UUID and a retained managed form references its previous UUID
- **THEN** preparation recompiles the affected form stream and includes it with the edited provider
- **AND** preparation verifies the exact native substitutions and preserves the form declaration, unchanged embedded module and unrelated literals

#### Scenario: A retained form still names a removed item

- **WHEN** the provider removes a name still referenced by a retained form
- **THEN** preparation refuses to produce a packet with that link
