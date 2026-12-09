## ADDED Requirements

### Requirement: Rebind predefined subkonto from a partial configuration export

For a verified partial baseline, CRS SHALL identify retained account
subkonto that use a predefined name being assigned a new UUID, including
when their files are absent from the editable workspace.

#### Scenario: Only the provider XML is materialized

- **WHEN** a provider changes the UUID of an existing name referenced by an unchanged account
- **THEN** the packet includes the provider `.7` and every affected account `.9` from the pinned source
- **AND** unchanged account XML is taken from the verified baseline and unrelated records are preserved

#### Scenario: A retained account still requests a deleted name

- **WHEN** the provider removes a predefined name with a surviving account reference
- **THEN** CRS rejects the preparation unless the requested account data replaces or clears that reference
