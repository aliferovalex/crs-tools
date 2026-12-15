## MODIFIED Requirements

### Requirement: Prepare confirmed inherited catalog data from the main configuration

CRS SHALL accept a main CF as a source of inherited fields for a new adopted
catalog that declares only its binding. It SHALL verify root membership, name
and native layout, preserve extension identity and types, and keep main forms,
form assignments and verified inline collections outside the extension
declaration. It SHALL reject
unverified differences.

#### Scenario: An adopted catalog and its dependent schema are prepared from XML and the main CF

- **WHEN** the current base CFE and complete target XML register a catalog without local forms or assignments and a dependent schema
- **AND** the supplied main CF contains the catalog at the declared binding and its native body differs only in the confirmed fields
- **THEN** the packet preserves the inherited native catalog values and verifies the schema dependency by the extension catalog UUID

#### Scenario: The main catalog has a registered default form

- **WHEN** a form is registered only on the matching catalog in the main CF and a main form role points to that form
- **THEN** the packet contains neither the main form nor a local assignment
- **AND** preparation verifies that any ignored main form role belongs to the registered main form collection

#### Scenario: Only the main catalog declares attributes and tabular sections

- **WHEN** the main catalog contains attributes or tabular sections, including columns, and the extension declares no local rows in either collection
- **THEN** CRS verifies those native collections and leaves both collections empty in the extension declaration
- **AND** other differences, including an unverified reference to an attribute, are not treated as collection content

#### Scenario: The main CF contains unverified differences

- **WHEN** the declared base catalog is absent from the root collection or has a different name, layout or fields outside the confirmed scope
- **THEN** preparation refuses to publish a packet
