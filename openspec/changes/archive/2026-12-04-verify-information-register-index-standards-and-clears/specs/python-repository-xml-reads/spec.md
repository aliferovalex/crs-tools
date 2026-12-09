## ADDED Requirements

### Requirement: Read standard information register index fields

Where the native information register index contains supported standard field
selectors, CRS SHALL recover Period, Recorder, LineNumber, and Active in
their original positions. It SHALL preserve an unknown selector as an
unsupported resource.

#### Scenario: A recorder-subordinate register has an index on a standard field

- **WHEN** a recognized standard selector is present in the index
- **THEN** the exported AdditionalIndexes.xml contains its platform field name at the corresponding position
