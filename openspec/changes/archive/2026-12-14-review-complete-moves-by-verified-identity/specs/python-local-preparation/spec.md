## ADDED Requirements

### Requirement: Full XML review pairs files by verified identity

CRS SHALL use verified owner moves in complete CF and CFE review. It SHALL preserve bounded preview generation and compute the digest over the full diff.

#### Scenario: A resource moves without an edit
- **WHEN** a whole resource is unchanged at its verified new location
- **THEN** the review identifies the previous path and the new path as a rename without a content change

#### Scenario: Two changed bundles keep identical physical files
- **WHEN** two owners exchange names and both accept the previous occupants' bytes
- **THEN** the review includes the real resource edits, dropped members and added members even when the physical paths show no change

#### Scenario: Invalid relocation evidence
- **WHEN** a review mapping has a missing source or multiple old paths targeting one path
- **THEN** review generation fails without publishing a partial diff
