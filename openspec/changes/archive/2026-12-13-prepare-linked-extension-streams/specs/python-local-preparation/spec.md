## ADDED Requirements

### Requirement: Addressed linked extension streams
For an existing own extension resource whose declaration is omitted, preparation SHALL allow whole stream changes with verified dependency changes when the scoped compilation and the full resource verifier prove the target. It SHALL retain the owner body, unrelated links and untouched stream versions.

#### Scenario: An existing resource changes its provider set
- **WHEN** a whole supported resource in a registered extension references a new provider or stops referencing a previous one
- **THEN** preparation resolves the source and target in the same revision, verifies native dependencies and includes only the selected stream changes and reconciled owner metadata in the packet

#### Scenario: The proof is incomplete
- **WHEN** a required provider, a source link or a version-bound supporting payload cannot be verified, or compilation changes unselected records
- **THEN** preparation fails before producing a placement packet

#### Scenario: An omitted provider hides a source permission
- **WHEN** the scoped export appears identical to submitted rights because a form referenced by the native source is absent from the source links
- **THEN** preparation rejects the incomplete proof before reporting an unchanged resource
