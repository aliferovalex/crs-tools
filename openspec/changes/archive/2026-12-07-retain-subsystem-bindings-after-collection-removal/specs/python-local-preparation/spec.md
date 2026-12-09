## MODIFIED Requirements

### Requirement: Resolve new external managed forms in subsystem content

CRS SHALL prepare a whole subsystem declaration that includes external managed forms created in the same complete or partial configuration package. When a form is replaced at the same qualified path, the submitted target reference SHALL bind to the new UUID and SHALL NOT keep the retired UUID.

#### Scenario: An added cube form and a replaced table form

- **WHEN** a managed form is added to an external cube and a table form is replaced under its previous name, and a submitted subsystem refers to both forms
- **THEN** the packet contains both newly declared form UUIDs and the native subsystem links match their reference positions
- **AND** the source table form UUID is retired and the final baseline preserves both registrations and references

#### Scenario: An existing subsystem keeps the same form name on replacement

- **WHEN** a whole existing subsystem declaration keeps a reference to the qualified name of a table form replaced under the same name
- **THEN** the source reference is verified against the retired UUID and the target reference against the newly declared UUID

#### Scenario: Edit existing subsystem content with a form supplied by resource_cf

- **WHEN** a verified resource CF supplies the replacement form and the existing subsystem declaration changes its properties and Content order
- **THEN** the packet preserves the supplied form records and compiles the submitted subsystem properties and ordered references with the replacement UUID
- **AND** the reverse export matches the whole submitted declaration

#### Scenario: Register new nested subsystems that refer to a form supplied by resource_cf

- **WHEN** new parent and nested subsystem declarations refer to the managed external form supplied by a verified resource CF
- **THEN** the packet registers both subsystems with their respective owners, binds their Content positions to the final form UUID, and preserves the supplied form records
- **AND** the reverse export retains the ordered references and the whole submitted declarations

#### Scenario: Register a new external source and a subsystem together

- **WHEN** a whole external source with a managed form is supplied by a verified resource CF and a new subsystem refers to that form
- **THEN** the complete package retains both root registrations, preserves the supplied external source records, and binds subsystem Content to the form in the new source

#### Scenario: Remove a registration while creating subsystems with a supplied form

- **WHEN** the same working tree removes an unreferenced constant and adds subsystems that refer to a replacement external form supplied through resource CF
- **THEN** the packet removes the retired registrations, includes the new subsystem registrations, and binds their ordered Content to the verified replacement UUID
- **AND** it preserves the supplied form records and the reverse export matches the submitted subsystem declarations
