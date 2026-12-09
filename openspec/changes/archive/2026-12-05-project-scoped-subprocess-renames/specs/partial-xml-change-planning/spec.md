## ADDED Requirements

### Requirement: Partial preparation resolves established graphical subprocess links

Partial preparation SHALL resolve unchanged typed subprocess selectors in submitted flowcharts and graphical schemas after a stable-UUID rename, using verified source file ownership and native links. CRS SHALL preserve explicit graph edits and verify the assembled XML by reverse export.

#### Scenario: An existing scheme is edited alongside a rename

- **WHEN** a process keeps its UUID and the user changes a separate property of a graphical resource that still uses the former name
- **THEN** the packet preserves the edit and the resource reference keeps its original UUID

#### Scenario: Partial advancement refreshes a projected scheme

- **WHEN** a compiled packet is confirmed and the working resource still matches the reviewed original
- **THEN** the verified effective XML is saved and the working file is updated with checksum conflict protection
