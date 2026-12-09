## ADDED Requirements

### Requirement: Addressed reverse export selects streams by owner descriptor

When reverse-exporting a compiled projection, addressed preparation SHALL select its owned streams by the names declared in the projected object descriptor. The selection SHALL accept the coexistence of retained and changed stream version encodings. Validation of repository snapshot version tokens and commit versions SHALL still use their respective protocol encodings.

#### Scenario: An addressed edit is verified alongside retained streams

- **GIVEN** a compiled projection contains retained streams and changed streams represented by different version encodings
- **WHEN** preparation reverse-exports the selected object to verify its target XML and BSL
- **THEN** it selects the exact stream names declared by the descriptor and keeps the existing content checks
- **AND** the encoding used by another stream does not prevent verification
