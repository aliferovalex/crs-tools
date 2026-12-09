## MODIFIED Requirements

### Requirement: Prepare one whole embedded managed form module

With the address and expected object version of an existing managed form, CLI
and MCP SHALL accept a directory containing one or more whole canonical
`Ext/Form/Module.bsl` files as the only submitted files. The explicitly selected
form SHALL have its module in the input. The operation SHALL use pinned native
content and stock ibcmd-rs without a full configuration download.

#### Scenario: Write or clear the embedded module

- **WHEN** the caller submits new, changed, or explicitly empty whole BSL
- **THEN** the review shows the module change and the local packet updates the form stream
- **AND** the declaration, graph, other streams, and bytes outside the BSL slot are preserved

#### Scenario: Unchanged text

- **WHEN** all submitted BSL files match their current native modules
- **THEN** preparation reports no changes and produces no packet

#### Scenario: Binding or verification fails

- **WHEN** any path, managed-form stream, pinned identity, or compiled result cannot be verified
- **THEN** preparation fails without producing a packet or writing to the repository

#### Scenario: Change multiple forms together

- **WHEN** the caller submits module changes for multiple forms
- **THEN** CRS verifies all owners and uses one indexed compiler invocation and one packet
- **AND** only forms with changed BSL enter the packet, with their complete witnessed source versions
