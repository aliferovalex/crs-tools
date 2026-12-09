## ADDED Requirements

### Requirement: Rebind typed references in unchanged addressed declarations

When whole addressed metadata replaces an inline identity at the same qualified path, CRS SHALL include an unchanged dependent declaration when its pinned repository relations identify a candidate, the old typed reference is confirmed in its native body, and its verified whole source XML resolves to that qualified path or generated type alias.

#### Scenario: An accounting register still names both replaced flags

- **WHEN** a whole chart declaration replaces an accounting flag and an extended-dimension accounting flag while preserving their names
- **AND** an unchanged accounting register resource has proven typed references to those flags
- **THEN** the addressed packet contains the chart and the recompiled register
- **AND** its review identifies the native-only changes and its whole inverse register XML matches the source declaration
- **AND** the final graph contains the new references and no references to the retired UUIDs

#### Scenario: Candidate cannot be confirmed

- **WHEN** a candidate has a graph relation without a matching native typed value or a matching declared selector
- **THEN** CRS does not infer a body change for that candidate
- **AND** the final native deletion checks still reject a surviving reference to a retired identity
