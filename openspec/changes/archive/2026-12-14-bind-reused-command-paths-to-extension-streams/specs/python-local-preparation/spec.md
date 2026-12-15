## ADDED Requirements

### Requirement: Extension command modules follow their verified identities at reused paths

CRS SHALL pair existing extension command modules by owner UUID and command UUID when command names change, including overlapping old and new paths. Preparation SHALL verify the final exported modules against the target and preserve unchanged native streams.

#### Scenario: Commands exchange names
- **WHEN** two commands under the same owner exchange names, carrying their own modules
- **THEN** only the owner body changes, both module versions are retained and only the owner is a capture target

#### Scenario: A moved module is edited
- **WHEN** one or both modules change relative to their original commands, even if the physical files remain unchanged
- **THEN** the packet updates exactly the edited module keys and the review shows each command's previous path and content change status

#### Scenario: A binding differs from the verified move
- **WHEN** a module stream does not match the previous or projected command path
- **THEN** preparation fails without producing an approvable packet
