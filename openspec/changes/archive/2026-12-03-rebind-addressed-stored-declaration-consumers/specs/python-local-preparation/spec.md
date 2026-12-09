## MODIFIED Requirements

### Requirement: Rebind typed references in unchanged addressed declarations

When whole addressed metadata replaces an inline or stored identity at the same qualified path, CRS SHALL include an unchanged dependent declaration when its pinned repository relations identify a candidate, the old typed reference is confirmed in its native body, and its verified whole source XML resolves to that qualified path or generated type alias. For a stored replacement, the source UUID SHALL be in the removal set and the target UUID in the creation set.

#### Scenario: An accounting register still names both replaced flags

- **WHEN** a whole chart declaration replaces an accounting flag and an extended-dimension accounting flag while preserving their names
- **AND** an unchanged accounting register resource has proven typed references to those flags
- **THEN** the addressed packet contains the chart and the recompiled register
- **AND** its review identifies the native-only changes and its whole inverse register XML matches the source declaration
- **AND** the final graph contains the new references and no references to the retired UUIDs

#### Scenario: A constant and subsystem still name a replaced catalog

- **WHEN** an addressed lifecycle removes a catalog and creates its replacement under the same qualified metadata path
- **AND** unchanged declarations refer to its original generated TypeId or its original UUID
- **THEN** preparation recompiles the verified declaration consumers
- **AND** their XML stays unchanged while their native references and repository relations select the replacement catalog
- **AND** the original catalog is removed in the same package

#### Scenario: An unchanged consumer is a nested subsystem

- **WHEN** a verified nested subsystem is a declaration consumer of the replaced object
- **THEN** preparation can use scoped CF export to verify its canonical path, UUID and native parent
- **AND** the subsystem is prepared under its existing owner

#### Scenario: Candidate cannot be confirmed

- **WHEN** a candidate has a graph relation without a matching native typed value or a matching declared selector
- **THEN** CRS does not infer a body change for that candidate
- **AND** the final native deletion checks still reject a surviving reference to a retired identity
