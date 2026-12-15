## ADDED Requirements

### Requirement: Compile XML changes beside retained adopted XDTO packages

For a supported extension format, CRS SHALL prepare an XML change when
ibcmd-rs rejects the unchanged declaration of an existing adopted XDTO
package, provided the declaration and presence of the local schema are
verified and preserved. The final candidate SHALL retain the original
packed XDTO body and reproduce the complete requested export.

#### Scenario: An unrelated declaration or stream changes

- **WHEN** a supported change keeps the adopted XDTO declaration and its
  schema unchanged
- **THEN** the packet contains only records affected by the requested change
- **AND** the adopted XDTO's dependency, body and optional stream are retained

#### Scenario: An existing local schema is replaced

- **WHEN** the edited tree replaces the existing schema of a retained XDTO
  package with the same declaration and the desired schema matches the main
  configuration
- **THEN** the packet contains the verified schema stream and retains the
  original XDTO body and dependency
- **AND** the compiler output and reverse export match the complete requested schema
