## ADDED Requirements

### Requirement: Rebind predefined subkonto values in CFE

For a verified own account chart using a retained characteristic types
chart, CRS SHALL reconcile subkonto values when a predefined name in the
provider points to a new UUID. It SHALL preserve the account UUID, order
and turnover flags when the account XML is semantically unchanged.

#### Scenario: An existing subkonto name gets a new predefined UUID

- **WHEN** a provider changes the UUID of an existing name referenced by an unchanged account XML file
- **THEN** the packet changes the provider `.7` and every affected account `.9`
- **AND** unchanged chart declarations and unrelated account streams remain intact

#### Scenario: A requested account still references a deleted subkonto name

- **WHEN** the provider removes a name still referenced by an unchanged account XML file
- **THEN** CRS rejects preparation unless the requested account data replaces or clears that reference
