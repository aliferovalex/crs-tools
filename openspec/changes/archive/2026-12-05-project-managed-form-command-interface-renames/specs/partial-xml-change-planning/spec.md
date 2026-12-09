## ADDED Requirements

### Requirement: Partial preparation refreshes verified managed form interface selectors

Partial preparation SHALL project supported selectors from the pinned source form stream, using the same metadata identity and native panel rules as complete preparation.

#### Scenario: A form edit accompanies changes to metadata names

- **WHEN** the submission changes metadata names and edits an existing managed form interface
- **THEN** the effective Form.xml refreshes verified former selectors and retains the independent edit
- **AND** preparation preserves the submitted bytes until the prepared changes are applied
