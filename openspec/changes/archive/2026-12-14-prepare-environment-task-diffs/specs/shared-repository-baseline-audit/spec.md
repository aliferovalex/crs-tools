## ADDED Requirements

### Requirement: Review an environment task before preparing a local packet
CLI and MCP SHALL present effective task changes including committed, staged, unstaged and new non-ignored files, separate incoming changes, and a digest over exact inputs. The comparison SHALL check repository heads by default and distinguish an offline preview.

#### Scenario: Sparse checkout with upstream activity
- **WHEN** the environment has advanced and only part of its tree is materialized
- **THEN** the comparison reports incoming changes or pending refresh separately and does not propose deletion of skipped paths

### Requirement: Prepare one reviewed component without repository writes
Preparation SHALL require a matching review digest, current component binding and integrated mirror. It SHALL use existing local packet preparation for the selected component and verify packet provenance without capture, placement or changing the task.

#### Scenario: Prepare a reviewed module
- **WHEN** a single existing BSL module changes and its reviewed source is current
- **THEN** preparation selects the registered profile, checks the original module digest and returns the local packet for subsequent planning

#### Scenario: Ambiguous or stale input
- **WHEN** the task changes after review, multiple changed components lack a selection, the server advances or the packet belongs to another revision
- **THEN** preparation refuses to publish a successful result
