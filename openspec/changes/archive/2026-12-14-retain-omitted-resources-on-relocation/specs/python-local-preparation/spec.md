## ADDED Requirements

### Requirement: Retain whole unsubmitted resources across a sparse CF relocation

Sparse CF preparation SHALL recover all files of a wholly omitted supported resource from the verified basis when its native key, owning UUID and representation remain unchanged and all output paths have verified destinations.

#### Scenario: An unchanged compound resource moves with its owner
- **WHEN** a whole declaration renames its owner and no target files of an existing compound resource are supplied
- **THEN** preparation uses the verified source files at their new paths and reproduces the full submission's packet content and requested objects
- **AND** replay and promotion keep the unchanged stream version and complete exported file set

#### Scenario: A resource has a conflicting or explicit input
- **WHEN** a resource has submitted files, an explicit removal, a change of representation, ambiguous ownership or a changed source digest
- **THEN** preparation SHALL NOT infer a whole unchanged resource
- **AND** it validates the explicit operation or rejects the unsafe input before placement
