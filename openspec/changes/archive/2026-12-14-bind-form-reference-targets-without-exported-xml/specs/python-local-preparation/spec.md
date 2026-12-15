## ADDED Requirements

### Requirement: Native reference targets of represented form owners
When an existing managed form uses a represented stationary main object whose reference target declaration is unavailable, CRS SHALL support proven direct and tabular crossings in local CF preparation without writing the context owners.

#### Scenario: Dereference a stationary target
- **WHEN** the current registration, reference TypeId, native target fields and compiled binding agree
- **THEN** addressed and partial preparation SHALL reproduce the form content and strong link of the full-input control without changes to either owner
- **AND** dropping the last crossing SHALL remove only the dependency no longer needed by the form

#### Scenario: Missing target evidence
- **WHEN** the linked owner is stale, unregistered or ambiguous, the generated type differs or the requested native field is unproven
- **THEN** the linked context SHALL NOT authorize the package
