## ADDED Requirements

### Requirement: Match the native compression of addressed standalone modules on 8.3.27

When preparing a changed standalone module from a revision 6 source snapshot for the 8.3.27 platform series, Python SHALL compress the verified decoded target stream using raw DEFLATE at level 6 and memory level 9. It SHALL calculate the stream version from the actual packed bytes and use that version in the native metadata and the external stream list.

#### Scenario: An addressed standalone module is edited

- **WHEN** ibcmd-rs returns a verified changed standalone module and its source object uses revision 6 on 8.3.27
- **THEN** the packet contains the module compressed with the platform profile and both version fields contain its SHA-1
- **AND** the original packed owner body and untouched stream versions are retained

#### Scenario: A different stream format is prepared

- **WHEN** an addressed change uses an embedded managed-form module, an older metadata revision or a different platform series
- **THEN** preparation uses the existing stream compression behavior
