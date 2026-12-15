## ADDED Requirements

### Requirement: Check candidate revision 5 reuse with addressed byte comparisons

A clone baseline experiment SHALL pin the target repository and local source generation. It SHALL independently compare sample target records against source records using the same registration and version tokens. It SHALL report compressed and decoded byte agreement and the tested scope separately.

#### Scenario: An equal revision 5 token is independently sampled

- **WHEN** an addressed target snapshot returns a sampled record advertised with a matching token
- **THEN** the audit compares the source and target payloads and reports any disagreement
- **AND** unsampled records retain candidate status.

### Requirement: Assemble an experimental clone overlay from the target delta

The experiment SHALL use target metadata to select addressed changes and define the final inventory. It SHALL exclude source-only entries and preserve the source generation. The resulting evidence SHALL identify its scope and whether content is materialized to a standalone file.

#### Scenario: Some target records differ from the source generation

- **WHEN** the pinned target advertises changed, added or removed records
- **THEN** the experiment reads changed and added records from the target and omits removals
- **AND** the assembled image is labelled experimental while reused bytes lack independent verification.

#### Scenario: An owner body changes while its stream keeps the same token

- **WHEN** the owner registration and stream key still match and only the owner body token differs
- **THEN** the experiment addresses the changed body independently
- **AND** it keeps the stream as a reuse candidate without requesting the stream payload as part of the delta.
