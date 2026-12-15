## ADDED Requirements

### Requirement: Complete resource edits under renamed owners from verified CF declarations

Sparse CF preparation SHALL support a submitted resource of an existing stored child under its renamed owner when the source CF and frozen XML establish the same child UUID, owner, class and name. The edited resource SHALL remain explicit and SHALL be checked against the compiled output.

#### Scenario: An existing form has only one edited file at its new owner path
- **WHEN** the owner is renamed with its UUID preserved and only the layout or only the form module is submitted under its new path
- **THEN** preparation uses the frozen declaration and verified missing counterpart and produces equivalent object and stream content to a complete submission
- **AND** replay verifies inherited files and preserves the explicit edit

#### Scenario: Inconsistent or unbound resource input
- **WHEN** a declaration cannot be matched to the native registration or the submitted files conflict with the original path
- **THEN** preparation rejects the ambiguous change without treating the resource as an untouched branch
