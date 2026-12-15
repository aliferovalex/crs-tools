## ADDED Requirements

### Requirement: Resolve resource ownership from bounded snapshot candidates

Preparation SHALL resolve resource paths without exhaustively testing unrelated streams, preserving every applicable source and destination key, target precedence and ambiguity checks.

#### Scenario: An edit mixes whole and compound resources across a rename
- **WHEN** primary files, companions, module binaries and unrelated files are supplied
- **THEN** the complete binding, whole-stream and requested sets match exhaustive application of the canonical route rules
- **AND** conflicting owners of a selected path remain an error

#### Scenario: A resource plan processes the same XML in several phases
- **WHEN** several steps require the same verified declaration snapshot
- **THEN** they can reuse a pass-local interpretation without sharing mutable plan additions
- **AND** a changed selection, a new input scan and independent review cannot reuse stale declarations
