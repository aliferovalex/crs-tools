## ADDED Requirements

### Requirement: Baseline orchestration independent of agent preparation
The native layer SHALL initialize a workspace from a bound repository and advance a prepared baseline without importing agent preparation. CLI initialization and environment export SHALL share initialization logic.

#### Scenario: An existing main configuration needs synchronization
- **WHEN** a caller requests a workspace from an existing native cache and no reusable XML baseline matches
- **THEN** the baseline service refreshes via the bound delta, checks the repository version and exports the selected generation
- **AND** a failed delta does not trigger a full download

#### Scenario: The workspace is current
- **WHEN** the current baseline is reusable
- **THEN** the service rechecks the repository version without requesting a graph or running the compiler

#### Scenario: A verified commit advances its receipt
- **WHEN** completion needs a refreshed generation for the approved receipt
- **THEN** it refreshes the directory selected by the receipt and passes its generation and the committed packet hash to baseline advancement
