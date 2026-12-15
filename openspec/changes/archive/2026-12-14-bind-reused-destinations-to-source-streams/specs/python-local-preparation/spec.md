## ADDED Requirements

### Requirement: Select current payloads by verified file origin

During a partial CF relocation CRS SHALL compare submitted content with the source of the same stream identity. The previous occupant of a reused destination SHALL NOT hide an edit or supply its evidence.

#### Scenario: Two owners exchange names and one receives the previous destination content
- **WHEN** the submitted target is byte-identical to the former destination but differs from the verified source of the moved stream
- **THEN** the plan requests that edited owner's current stream and exposes the target file
- **AND** preparation with the planned snapshots succeeds, the diff shows the edit and the previous stream version of the untouched owner is preserved
- **AND** withholding the edited stream still prevents packet approval

#### Scenario: An unstructured compound resource follows a stable owner
- **WHEN** every verified output moves with identical bytes or equivalent XML, the set of outputs remains the same and the stream has no structured dependencies
- **THEN** the move alone does not require the owner's stream payload
- **AND** complete and inherited copies of the same bundle yield the same routes
- **AND** a missing, added or changed member cannot use this preservation rule

#### Scenario: An attachment disappears alongside a metadata edit
- **WHEN** a whole bundle omits a previous attachment and another declaration is edited in the same submission
- **THEN** the mixed plan requests the bundle's current stream even if none of its remaining files changed
- **AND** the submitted target omits the attachment and the review shows its removal
