## ADDED Requirements

### Requirement: Addressed preparation projects retained journal and sequence references

Addressed preparation SHALL project the current readable paths of retained UUIDs in native-proven document journal and sequence reference lists. A source inline mapping SHALL be matched to the UUID of its owning column or dimension. CRS SHALL preserve explicit edits and verify the whole effective declaration.

#### Scenario: A dependent declaration has an independent edit

- **WHEN** a caller renames a document or its attribute while editing a journal column or a sequence dimension that still refers to the previous name
- **THEN** the packet preserves the declaration edit and the original reference UUIDs under the current metadata paths

#### Scenario: Only the readable references change

- **WHEN** the compiled journal or sequence declaration has no independent change
- **THEN** its native body and unaffected stream versions are retained
