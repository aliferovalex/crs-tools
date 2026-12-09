## ADDED Requirements

### Requirement: Preserve frozen main section interface references on subsystem rename

CRS SHALL prepare a subsystem rename with a preserved UUID when a verified main section interface references the prior qualified name and its XML is absent from the partial working tree.

#### Scenario: An unmaterialized interface refers to a renamed subsystem

- **WHEN** a subsystem is renamed and the unchanged main section command interface is present only in the partial basis
- **THEN** the packet preserves the subsystem UUID and the byte-identical native interface stream and version
- **AND** reverse export and promotion preserve the new qualified name and keep the interface unmaterialized in the working directory
