## ADDED Requirements

### Requirement: Preserve frozen home page references on common form rename

CRS SHALL prepare a common form rename with a preserved UUID when a verified home page still references the prior qualified name and its XML is absent from the partial working tree.

#### Scenario: An unmaterialized home page references a renamed form

- **WHEN** a common form is renamed and the unchanged home page is only in the partial basis
- **THEN** the packet preserves the form UUID and the home page's native bytes and stream version
- **AND** reverse export and baseline promotion use the new qualified name and keep the working file unmaterialized
