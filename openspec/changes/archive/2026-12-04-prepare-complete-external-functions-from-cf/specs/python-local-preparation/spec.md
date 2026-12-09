## ADDED Requirements

### Requirement: Prepare complete external source functions from a supplied CF

Complete local preparation SHALL accept a resource_cf from the same
configuration for a changed nonempty function collection in a complete
ExternalDataSource XML declaration. CRS SHALL verify the owner registration
and function identities, include the selected block hash in the result and
require the complete reconstructed XML to match the target before producing
the package.

#### Scenario: Compile functions and independent changes in one workspace

- **WHEN** a complete workspace edits or creates an external data source with functions present in resource_cf
- **THEN** the packet uses the verified function bytes and preserves the other requested XML changes according to the whole-tree comparison

#### Scenario: Reject stale donor content

- **WHEN** a supplied registered block has the right identities but does not render the requested XML functions
- **THEN** CRS rejects the local preparation
