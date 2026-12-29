## ADDED Requirements

### Requirement: Verified final CF subtree transitions
For partial and complete CF baselines CRS SHALL derive final additions, removals, edits and renames from verified UUIDs, classes, parent registrations and stream ownership. It SHALL retain the previous tree on incomplete evidence and preserve the requested history mode.

#### Scenario: Renamed owner with an edited child
- **WHEN** a surviving owner changes its registered name and a child stream changes
- **THEN** CRS verifies both registrations, projects the affected branch at its canonical target paths and updates coverage and type owners
- **AND** complete coverage requires matching platform inventory including nested metadata

#### Scenario: Deleted subtree
- **WHEN** an entire registered branch vanishes from the target generation
- **THEN** only verified outputs of its former producers are removed and surviving registrations are checked in order

#### Scenario: Unproven change
- **WHEN** a selected file is missing, paths collide, ownership changes or dependencies remain unverified
- **THEN** CRS refuses the transition before publishing any new baseline
