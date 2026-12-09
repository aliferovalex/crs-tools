## ADDED Requirements

### Requirement: Reuse the active verified XML workspace

On a repeat workspace initialization request CRS SHALL reuse the active full or partial baseline for the same working directory and mode when the current repository identity and version, platform and verified native cache binding match the baseline.

#### Scenario: An existing workspace is current

- **WHEN** a caller initializes the same working directory and mode with no repository version change
- **THEN** CRS checks the active baseline and native CF binding, returns the same baseline identity with `reused=true`, and preserves edited files without requesting the object graph or running the compiler.

#### Scenario: The active baseline cannot be reused

- **WHEN** a caller requests a new working directory or a different mode, or the native version does not match the baseline
- **THEN** CRS follows normal initialization with the existing directory and version safeguards.
