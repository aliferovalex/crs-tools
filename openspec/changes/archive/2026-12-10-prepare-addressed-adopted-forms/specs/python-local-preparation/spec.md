## ADDED Requirements

### Requirement: Prepare addressed local edits to retained adopted managed forms

When a selected managed form has a verified inherited native layout, CRS SHALL use the addressed snapshots to verify its declaration and owner registration and export its complete layout and module. An addressed edit with unchanged dependencies SHALL retain the form body and inherited layout and version only the resulting whole stream. The preparation SHALL use the registry pinned to the same repository version.

#### Scenario: An adopted common or document form changes its local layout

- **WHEN** the current addressed snapshots include the form, its canonical owner and the extension root, and the target whole layout changes only the local form
- **THEN** CRS SHALL prepare the new stream from those snapshots and verify the resulting files
- **AND** the inherited layout, declaration, registration and relations SHALL be retained
- **AND** the native stream version in the revision-6 packet SHALL equal the SHA-1 of the packed stream

#### Scenario: The selected snapshots or edit do not justify retaining the adopted form

- **WHEN** the current native owner collection omits the selected form or the edit changes its inherited layout
- **THEN** CRS SHALL refuse addressed preparation before producing a packet
