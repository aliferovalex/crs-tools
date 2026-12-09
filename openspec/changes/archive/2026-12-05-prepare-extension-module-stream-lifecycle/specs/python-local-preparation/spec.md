## ADDED Requirements

### Requirement: Prepare standalone module stream inventory changes from an extension CFE

In the base_cfe route, Python SHALL allow a standalone module stream to be added to or removed from an existing owner only when the verified compiler export identifies the module file and native ownership, and the complete XML and BSL tree shows that file addition or removal.

#### Scenario: An existing report gains its first object module while another module stream is removed

- **WHEN** ibcmd-rs emits a new independent module stream and omits the removed module stream
- **THEN** one prepared packet includes both existing owners
- **AND** the added stream uses the exact compiled packed bytes and its SHA-1
- **AND** the removed stream is absent from the final stream map and payload
- **AND** unaffected stream versions and owner bodies are preserved

#### Scenario: An existing BSL file is empty

- **WHEN** the verified target contains an empty BSL file and its native stream remains present
- **THEN** preparation clears the module text and retains its stream

#### Scenario: The scope or ownership is uncertain

- **WHEN** the delta includes an object lifecycle change, an embedded form module removal or an unverified stream owner
- **THEN** preparation refuses to publish a ready artifact
