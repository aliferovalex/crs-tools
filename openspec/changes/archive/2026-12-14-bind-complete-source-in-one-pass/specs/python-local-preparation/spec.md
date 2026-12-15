## ADDED Requirements

### Requirement: Complete source binding before XML compilation
Full preparation SHALL bind its base CF to the repository root and source records before compiling XML. It SHALL obtain rename descriptors, check original versions and compare bodies during one admission pass over explicit snapshots. Verified cache and archive inputs SHALL keep their existing identity and content checks.

#### Scenario: Explicit snapshots include unchanged objects
- **WHEN** a complete change is prepared from snapshots
- **THEN** each selected snapshot is parsed once during source admission including possible implicit dependencies
- **AND** owner bodies and declared streams are verified without collecting all an owner's stream payloads at once

#### Scenario: Another root contains the expected UUID elsewhere
- **WHEN** the root service record is malformed or its identity slot differs from the configuration
- **THEN** the source is rejected before compilation even if another field contains the expected UUID

#### Scenario: Native reuse
- **WHEN** the source is a frozen cache generation or a checked complete version file
- **THEN** the existing index is used for preparation without constructing a new set of explicit snapshots

#### Scenario: An existing main CF carries an extra service value
- **WHEN** a CF root record has the two standard fields and optionally a third unquoted Base64 value
- **THEN** full preparation, native cache checks, partial basis verification and main CF lookup for extension adoption use the same second-slot UUID without rewriting the optional value
- **AND** the extension's own CFE manifest and native root still use their format-specific checks
