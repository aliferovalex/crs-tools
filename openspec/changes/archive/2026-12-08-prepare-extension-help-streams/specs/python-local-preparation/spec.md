## ADDED Requirements

### Requirement: Prepare verified Help stream changes in a CFE

CRS SHALL prepare additions, edits and removals of Help streams for an existing CFE object when its compiled Help and the complete reviewed files agree. CRS SHALL bind the stream to the owner's UUID and native Help slot. The packet SHALL preserve the owner and unrelated streams for a Help-only edit.

#### Scenario: An existing CFE form gains or edits Help

- **WHEN** ibcmd-rs compiles a reviewed Help index, pages and attachments for the form
- **THEN** the packet contains the Help stream with the SHA-1 of its packed bytes
- **AND** the declaration and existing managed layout retain their bytes and stream versions

#### Scenario: An existing CFE form loses Help

- **WHEN** the complete review removes Help and the matching compiled stream is absent
- **THEN** the packet removes the Help stream while retaining the other streams

#### Scenario: The Help output points to another slot

- **WHEN** a result purports to bind a Help bundle to a different UUID or native suffix
- **THEN** CRS rejects the package before review is published
