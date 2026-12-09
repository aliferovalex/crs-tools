## MODIFIED Requirements

### Requirement: Prepare verified Help stream changes in a CFE

CRS SHALL prepare additions, edits and removals of Help streams when the compiled Help and the complete reviewed files agree. CRS SHALL bind the stream to the owner's UUID and native Help slot. The packet SHALL preserve the owner and unrelated streams for a Help-only edit. The same proof SHALL apply when creating, removing or replacing the owner.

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

#### Scenario: A form is created, replaced or removed with its Help

- **WHEN** a CFE change introduces or retires a form UUID and its Help stream
- **THEN** CRS uses the verified Help proof in the same object lifecycle as the form body and managed layout
- **AND** CRS rejects a Help stream lacking that proof

#### Scenario: The CFE compiler uses a temporary form representation while editing Help

- **WHEN** ibcmd-rs reports an existing Help export mismatch while compiling the target from an intermediate CFE
- **THEN** CRS applies the verified Help retry against that exact intermediate CFE
- **AND** CRS verifies both reviewed streams and preserves the original projected native fields and unchanged attachments
