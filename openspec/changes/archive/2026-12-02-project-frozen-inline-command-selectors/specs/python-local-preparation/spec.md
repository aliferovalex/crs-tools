## ADDED Requirements

### Requirement: Preserve frozen inline command selectors on owner rename

CRS SHALL preserve validated inline command references in the main section interface when their owner is renamed and the interface XML is available only in the partial basis.

#### Scenario: An interface references two inline commands of a renamed catalog

- **WHEN** a catalog and one of its two referenced inline commands are renamed with both command UUIDs preserved
- **THEN** the packet preserves the owner, command and module identities and the unchanged native interface version
- **AND** reverse export and promotion preserve the new qualified selectors without materializing the interface in the working directory
