## ADDED Requirements

### Requirement: Prepare mixed addressed BSL edits in one packet

The CLI and MCP SHALL prepare whole BSL files of existing embedded form
modules and existing independently stored editable modules in a single
addressed request. The explicitly selected owner and its expected version
SHALL identify a member of the submitted group. Each path and source stream
SHALL be verified in the same pinned repository state.

#### Scenario: Compile form and standalone modules together

- **WHEN** a caller supplies whole BSL files for a form and other existing modules
- **THEN** CRS compiles the changed files with ibcmd-rs and produces one local packet
- **AND** it preserves bodies, layouts, standalone module companions, other
  streams, and each modified object's full source version

#### Scenario: Multiple BSL files owned by one object

- **WHEN** several submitted modules belong to the same current object
- **THEN** the packet contains one object record with its verified changed streams

#### Scenario: An existing editable module is stored as plain text

- **WHEN** a whole ordinary module replaces verified plain BSL without a module container
- **THEN** CRS uses the stock module packer and verifies its full text and standard info

#### Scenario: Unverified source or compiled contents

- **WHEN** any source owner or stream cannot be bound or a compiled module fails verification
- **THEN** the group is rejected before a packet is published
