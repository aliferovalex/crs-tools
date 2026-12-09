## ADDED Requirements

### Requirement: Prepare one whole embedded managed form module

With the address and expected object version of an existing managed form, CLI
and MCP SHALL accept its whole canonical `Ext/Form/Module.bsl` as the only
submitted file. The operation SHALL use pinned native content and stock
ibcmd-rs without a full configuration download.

#### Scenario: Write or clear the embedded module

- **WHEN** the caller submits new, changed, or explicitly empty whole BSL
- **THEN** the review shows the module change and the local packet updates the form stream
- **AND** the declaration, graph, other streams, and bytes outside the BSL slot are preserved

#### Scenario: Unchanged text

- **WHEN** the entire submitted BSL matches the current native module
- **THEN** preparation reports no changes and produces no packet

#### Scenario: Binding or verification fails

- **WHEN** the path, managed-form stream, pinned identity, or compiled result cannot be verified
- **THEN** preparation fails without producing a packet or writing to the repository
