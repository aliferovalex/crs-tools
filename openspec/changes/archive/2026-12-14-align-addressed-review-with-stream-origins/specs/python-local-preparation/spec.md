## ADDED Requirements

### Requirement: Addressed review follows verified relocation origins

CRS SHALL compare submitted relocated files and determine native-only changes against the verified previous path of their own owner. A submitted move SHALL be visible once even when both endpoint contents match. Opaque imports SHALL use file-level change indicators.

#### Scenario: Swapped owners keep all their streams
- **WHEN** two owners exchange paths with complete unchanged resource bundles
- **THEN** the review shows each move without a content change or a second deletion for its old path
- **AND** neither stream is rewritten

#### Scenario: New bytes equal the previous occupant's bytes
- **WHEN** one moved bundle adopts an opaque import identical to the former destination
- **THEN** the review marks only the edited import as changed against its owner's original bytes
- **AND** the packet replaces only the edited resource stream

#### Scenario: Moved bundle drops a member
- **WHEN** a whole replacement omits a previous companion with no surviving target
- **THEN** the review includes the removed member and the replacement remains subject to ordinary verification
