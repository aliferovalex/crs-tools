## ADDED Requirements

### Requirement: Show individual compiler export errors

When a compiler export cannot be recovered, CRS SHALL include the available
diagnostics for failed or refused opaque entries in the bounded preparation
error. CRS SHALL retain the complete structured report for internal recovery.

#### Scenario: An adopted table fails native export

- **WHEN** ibcmd-rs rejects the export and gives a reason for a failed table entry
- **THEN** CLI and MCP report the aggregate error and the reason associated with that entry
- **AND** preparation fails before producing a package.
