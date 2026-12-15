## ADDED Requirements

### Requirement: Independent frozen input and write decisions
Preparation SHALL validate frozen files independently of compiler initialization. Grouped addressed CFE preparation SHALL distinguish the verified set of source and target files from the native write set and SHALL retain the final input consistency check before publication.

#### Scenario: An immutable file is requested
- **WHEN** a caller supplies a frozen directory, relative file name, expected size and SHA-256
- **THEN** the reader validates containment, file type and integrity without loading preparation or compiler modules

#### Scenario: Submitted files and native writes differ
- **WHEN** a group contains verified implicit reference changes or inferred native dependencies
- **THEN** assembly uses the checked owner and stream plan while review preserves the original differences and the actual write set

#### Scenario: Input changes during preparation
- **WHEN** a submitted file changes after the initial snapshot
- **THEN** no package is published
