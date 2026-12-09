## ADDED Requirements

### Requirement: Preserve frozen selectors when an inline command alone is renamed

CRS SHALL project renamed inline command selectors when their owner keeps the same name and the root is recompiled with a verified main section interface from the partial basis.

#### Scenario: An inline command rename accompanies a root update

- **WHEN** a referenced command's name changes, its UUID and owner name survive, and a root change is prepared without working interface XML
- **THEN** the packet preserves the command and module UUIDs and the unchanged native interface version
- **AND** reverse export and promotion preserve the new qualified selector without materializing the interface in the working directory
