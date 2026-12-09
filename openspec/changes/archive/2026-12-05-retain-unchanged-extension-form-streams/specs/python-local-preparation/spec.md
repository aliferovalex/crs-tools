## ADDED Requirements

### Requirement: Preserve exact compiler platform selection for extension CFE

The extension compiler and export SHALL use the specified platform build when ibcmd-rs recognizes it. A release selector SHALL be used only when ibcmd-rs rejects the exact build as unknown before processing the configuration.

#### Scenario: An exact build exports a field omitted by a release selector

- **WHEN** ibcmd-rs accepts the platform build and the complete CFE export includes the field
- **THEN** the CFE preparation retains that export behavior and verifies the whole requested tree

### Requirement: Preserve unrelated managed form streams when compiling an extension CFE

In the repository-bound base_cfe route, Python SHALL reuse the original packed managed form stream when both export indexes unambiguously bind it to the same complete files and the requested declaration and files are unchanged. The final CFE SHALL pass a full reverse export check. Exact packed bytes of all other records SHALL be preserved from the compiled candidate.

#### Scenario: An unrelated module edit causes a form normalization

- **WHEN** ibcmd-rs changes a managed form stream whose complete XML and BSL have no requested changes
- **THEN** Python restores the original packed stream and its manifest digest
- **AND** the reviewed packet has no change for that stream

#### Scenario: A form edit or ambiguous binding remains

- **WHEN** the affected form is edited, its files cannot be bound unambiguously, or the repaired tree still differs
- **THEN** Python rejects any unresolved discrepancy before publishing the prepared artifact
