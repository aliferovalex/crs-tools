## ADDED Requirements

### Requirement: Addressed preparation resolves established graphical subprocess links

Addressed preparation SHALL resolve unchanged typed subprocess selectors in submitted flowcharts and graphical schemas after a stable-UUID rename, using verified source file ownership and native links. CRS SHALL preserve explicit graph edits and verify the assembled XML by reverse export.

#### Scenario: An existing scheme is edited alongside a rename

- **WHEN** a process keeps its UUID and the user changes a separate property of a graphical resource that still uses the former name
- **THEN** the packet preserves the edit and the resource reference keeps its original UUID

#### Scenario: A whole graphical resource is submitted without its declaration

- **WHEN** a canonical Flowchart.xml or graphical Template.xml belongs to an existing owner
- **THEN** CRS verifies its declaration and stream through pinned snapshots and includes the changed stream in the packet

#### Scenario: The graphical resource is omitted

- **WHEN** a process is renamed without an accompanying graphical resource
- **THEN** the native stream of that resource keeps its original version
