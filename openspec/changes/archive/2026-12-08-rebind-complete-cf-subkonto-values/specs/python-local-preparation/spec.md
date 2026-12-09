## ADDED Requirements

### Requirement: Rebind predefined subkonto from a complete main configuration export

For a version-bound complete CF and its target XML, CRS SHALL prepare a
same-name predefined UUID replacement in a retained characteristic types
chart when account data still refers to that name.

#### Scenario: An unchanged account XML uses the replaced value

- **WHEN** a provider changes the UUID of an existing name referenced by an unchanged account XML file
- **THEN** the packet includes the provider `.7` and every affected account `.9`
- **AND** unchanged declarations, unrelated streams, account identities, turnover and accounting flags are preserved
