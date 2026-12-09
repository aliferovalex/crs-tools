## ADDED Requirements

### Requirement: Inspect history affected by maintenance

The Python CLI and MCP SHALL provide a read-only preview of the committed
version records involved in rollback, truncation and merge. The preview SHALL
include the repository UUID, observed history endpoints, selected boundary or
interval, pagination, and a digest common to all pages of that observation.

#### Scenario: Inspect rollback or truncation

- **WHEN** a caller selects an existing boundary version
- **THEN** the preview returns the existing versions after it for rollback or before it for truncation
- **AND** it shows their observed UUIDs and current labels without requesting a CF

#### Scenario: Inspect merge

- **WHEN** a caller selects two distinct existing versions in ascending order
- **THEN** the preview includes the existing records between those versions, including both endpoints
- **AND** it does not predict which version identity or labels will survive a native merge

#### Scenario: Reject invalid or ambiguous inputs

- **WHEN** a boundary is missing or the server returns ambiguous version or label identities
- **THEN** the preview fails without a repository write
