## MODIFIED Requirements

### Requirement: Inspect history affected by maintenance

The Python CLI and MCP SHALL provide a read-only preview of the committed version records involved in rollback, truncation and merge. The preview SHALL include the repository UUID, observed history endpoints, the selected boundary or interval, pagination, a digest of the complete history observation common to all its pages, and the expected effect supported by the documented operation.

#### Scenario: Inspect rollback or truncation

- **WHEN** a caller selects an existing boundary version
- **THEN** the preview returns the existing versions after it for rollback or before it for truncation
- **AND** it shows their observed UUIDs and current labels without requesting a CF
- **AND** it reports the expected first and latest version identities and the expected remaining record count
- **AND** it reports a no-op when the affected range is empty

#### Scenario: Inspect merge

- **WHEN** a caller selects two distinct existing versions in ascending order
- **THEN** the preview includes the existing records between those versions, including both endpoints
- **AND** it reports consolidation into one version and the expected remaining record count
- **AND** it only identifies an expected history endpoint if that endpoint is outside the selected range
- **AND** it does not predict which version identity or labels will survive a native merge

#### Scenario: History changes between pages

- **WHEN** any observed version record or its labels change between two pages
- **THEN** the second page has a different observation digest

#### Scenario: Reject invalid or ambiguous inputs

- **WHEN** a boundary is missing or the server returns ambiguous version or label identities
- **THEN** the preview fails without a repository write
