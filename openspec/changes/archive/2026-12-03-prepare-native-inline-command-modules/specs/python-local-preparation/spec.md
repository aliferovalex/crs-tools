## ADDED Requirements

### Requirement: Prepare an inline command module from its whole BSL

CLI and MCP SHALL accept whole `Commands/<name>/Ext/CommandModule.bsl`
under the canonical path of an existing owner with a verified native command
layout. The address and expected version refer to the containing object.

#### Scenario: An existing command module is submitted

- **WHEN** the current pinned owner registers the named command feature and its editable stream
- **THEN** CRS prepares the edited stream under that owner, optionally in a mixed BSL group
- **AND** the body, command identity, other streams, and source version are preserved

#### Scenario: The binding is unproven

- **WHEN** the submitted path cannot resolve exactly to one current registered command stream
- **THEN** CRS rejects the preparation before publishing a packet
