## ADDED Requirements

### Requirement: Immutable Git XML baseline
After successful publication a managed partial Git environment SHALL bind its XML baseline to the exact commit, component tree, repository identity, version and inventory. Preparation SHALL verify selected blobs against coverage without reading the current branch or requiring a second XML directory.

#### Scenario: Another component advances
- **WHEN** another commit changes an extension or a configuration file
- **THEN** the previous binding still reads its original bytes and rejects a different tree or digest

#### Scenario: Interrupted publication
- **WHEN** synchronization fails after staging an incremental configuration tree
- **THEN** retry can project that verified tree, preserve unrelated edits and finish binding the published commit without freezing a second XML tree

#### Scenario: Workspace without Git
- **WHEN** a filesystem baseline is updated
- **THEN** its existing snapshot and verification rules remain in effect
