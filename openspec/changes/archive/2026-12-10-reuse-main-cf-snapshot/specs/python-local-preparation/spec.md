## MODIFIED Requirements

### Requirement: Prepare confirmed inherited object fields from the main configuration

CRS SHALL accept a main CF as a source of inherited fields for a newly
adopted form owner with a verified binding and a supported native profile. It SHALL verify root membership, name and
native layout, preserve extension identity and types, and verify main and
extension collections and assignments independently. It SHALL reject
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

#### Scenario: The first adopted catalog adds own inline rows

- **WHEN** the compiled extension adds its own attributes or tabular sections under a first adopted catalog
- **AND** the submitted main CF declares different rows and provides the verified inherited fields
- **THEN** the packet preserves the compiled extension rows, their order and UUIDs, and restores inherited fields
- **AND** matching generated type UUIDs keep their positions in the extension declaration
- **AND** preparation rejects a local UUID that is already an inline feature of the main catalog

#### Scenario: The first adopted catalog adds and assigns a local form

- **WHEN** the compiled extension registers an own form and an own template while the main catalog has a registered default form
- **THEN** the packet preserves the local stored records and extension form role, and restores inherited owner values from the main CF
- **AND** preparation verifies that each assignment belongs to its own form collection and that the form UUIDs do not overlap

#### Scenario: The first adopted document adds and assigns a local form

- **WHEN** a first adopted document with verified binding adds and assigns its own form
- **THEN** preparation restores the verified document numbering, posting and search fields from the matching main object while preserving the extension form and role
- **AND** preparation checks the document class in the main root and rejects changes outside the verified native fields and collections

#### Scenario: Newly adopted reports and data processors keep their configured standard commands

- **WHEN** a newly adopted report or data processor has a verified binding to the main CF, own forms and a native layout supported by both inputs
- **THEN** preparation restores the verified inherited scalar fields and retains the local forms, templates and assignments
- **AND** preparation restores the omitted auxiliary report variant field only for the confirmed layout transition

#### Scenario: Several adopted objects depend on the same main CF

- **WHEN** a single preparation reads inherited fields for multiple objects, including objects processed in staged compilation
- **THEN** preparation uses one primary CF index and one root inventory, reads only the needed object records, and verifies that the source CF has remained unchanged before publishing the candidate

#### Scenario: The main CF changes during preparation

- **WHEN** the main CF changes identity, size or modification time between the beginning of preparation and publication
- **THEN** preparation refuses to publish a candidate based on that CF

#### Scenario: The main CF contains unverified differences

- **WHEN** the declared base object is absent from the root collection or has a different name, layout or fields outside the confirmed scope
- **THEN** preparation refuses to publish a packet
