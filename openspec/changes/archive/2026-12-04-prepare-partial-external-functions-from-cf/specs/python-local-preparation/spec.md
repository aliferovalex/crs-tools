## ADDED Requirements

### Requirement: Prepare partial external source functions from a supplied CF

Partial local preparation SHALL accept a resource_cf from the same
configuration for a changed nonempty function collection in a complete
ExternalDataSource declaration. CRS SHALL verify the owner registration and
function identities, compare the complete reverse-exported declaration with
the target, and recheck the selected block hashes at packet preparation.

#### Scenario: Compile one function change in a sparse workspace

- **WHEN** a partial workspace submits a complete changed declaration of an existing external data source and the expected function block in resource_cf
- **THEN** preparation uses the supplied functions and produces a package with the requested declaration and any additional selected changes

#### Scenario: Create an external source alongside retained objects

- **WHEN** a partial workspace submits a new external data source declaration and registers it in the target root, with the functions in a matching resource_cf
- **THEN** preparation verifies the new owner, functions, and root registration and preserves unselected native records
