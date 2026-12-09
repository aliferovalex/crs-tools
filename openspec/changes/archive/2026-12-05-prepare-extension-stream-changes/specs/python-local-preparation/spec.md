## ADDED Requirements

### Requirement: Prepare grouped extension stream changes from a verified CFE

When changes.prepare receives base_cfe, Python SHALL bind its packed records to a current archive from the selected repository, compile the complete target XML using ibcmd-rs, and check its reverse export. For changed existing module and managed form streams, it SHALL verify their ownership and graph stability, build one preparation artifact, and expose its XML/BSL review through the ordinary commit planning operation.

#### Scenario: An existing module and form change together

- **WHEN** the compiled CFE changes only existing eligible streams and the form's native references remain stable
- **THEN** the packet contains their exact compiled packed bytes and SHA-1 stream versions
- **AND** unchanged bodies and stream versions are preserved
- **AND** the plan uses the configuration version from the verified original CFE root export
- **AND** preparation finishes without capturing or committing objects

#### Scenario: The CFE or delta cannot be bound to the source state

- **WHEN** the CFE differs from the selected repository archive or native changes exceed the supported graph and inventory
- **THEN** preparation fails before publishing a ready artifact
