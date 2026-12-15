## ADDED Requirements

### Requirement: Registered native standard field paths
Addressed and partial CF preparation SHALL support direct standard field paths of a managed form main object when the XML of its stationary registered owner is unavailable and native evidence is sufficient.

#### Scenario: An existing form adds or changes a standard field
- **WHEN** a whole layout refers to a standard field of a registered main object
- **THEN** preparation SHALL prove the real owner, main type and native field chain before accepting the compiled layout
- **AND** compiler-only owner inputs SHALL NOT introduce writes, captures or root changes

#### Scenario: Missing proof
- **WHEN** a path is unverified, refers to another field, traverses an unsupported member, or changes the referenced owner
- **THEN** preparation SHALL refuse the shortcut and SHALL NOT use the temporary declaration to prove real metadata
