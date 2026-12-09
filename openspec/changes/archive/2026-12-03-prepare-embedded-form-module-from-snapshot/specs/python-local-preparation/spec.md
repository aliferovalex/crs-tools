## ADDED Requirements

### Requirement: Addressed managed-form module compilation from a snapshot

CRS SHALL prepare or restore `Ext/Form/Module.bsl` for an existing managed
form from a verified addressed snapshot containing its native form stream.
The operation SHALL compile the BSL with indexed ibcmd-rs cf load without
requiring Form.xml, verify that all surrounding form bytes are unchanged,
and preserve the object body, graph and other stream versions.

#### Scenario: An existing form has no supported XML export

- **WHEN** the caller submits BSL for a verified managed form and the compiler cannot export its layout
- **THEN** preparation can produce a single-stream package using the original layout bytes

#### Scenario: The compiler changes native layout bytes

- **WHEN** the compiled form stream contains any change outside the BSL slot
- **THEN** preparation rejects the compiler result without publishing a packet
