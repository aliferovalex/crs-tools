## ADDED Requirements

### Requirement: Complete edits of existing companion files during a CF relocation

Sparse CF preparation SHALL recover the primary and missing companions for an existing compound resource after a rename when every submitted target file maps to a known output of that same verified stream and at least one submitted companion has changed.

#### Scenario: An existing attachment is edited at the new path
- **WHEN** a whole declaration renames the owner and only a changed existing attachment is supplied
- **THEN** preparation binds the edit to its original stream key and stages the verified baseline files at the new paths
- **AND** review and local promotion preserve the edit and the remaining files just as with a complete submission

#### Scenario: A partial submission does not prove a companion edit
- **WHEN** the resource primary is absent and the partial submission contains an unknown companion or only unchanged copies
- **THEN** preparation refuses to infer the missing resource files

#### Scenario: A whole primary is submitted
- **WHEN** a primary file is present during relocation
- **THEN** the complete resource rules continue to govern addition and deletion of companion files
