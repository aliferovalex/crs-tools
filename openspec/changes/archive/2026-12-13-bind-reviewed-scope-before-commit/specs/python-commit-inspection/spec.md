## ADDED Requirements

### Requirement: Prepared descriptors and approved operation scope agree before submission
For locally prepared CF and CFE changes the system SHALL check source identity boundaries and require a unique request entry matching each written descriptor on its wire fields. The plan SHALL derive its object and capture scope from the same prepared artifact. Before recording a new attempt the executor SHALL verify this projection against the approved plan.

#### Scenario: A request repeats a UUID or contradicts a written descriptor
- **WHEN** a request contains duplicate object identifiers, omits a written target or differs on class, parent, owner, name, position or either version token
- **THEN** preparation and strict inspection reject the inconsistent request before repository access

#### Scenario: Context and independent proof scopes
- **WHEN** a request carries unchanged context or verified position-only languages, a form is retained only in the graph or a removed object is absent from the request
- **THEN** the system preserves the independent write, removal, request and capture scopes and checks the corresponding proofs

#### Scenario: Reviewed fields do not match the sealed prepared packet
- **WHEN** the approved list of sources, captures, changes, retained language requests, source revision, partial baseline effect or removals differs from the prepared artifact
- **THEN** the submission fails locally before recording a new attempt or acquiring captures
