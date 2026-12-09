## ADDED Requirements

### Requirement: Compile information register additional indexes from whole XML

When resource_cf is absent, addressed, complete, and partial preparation SHALL
compile whole AdditionalIndexes.xml files of represented information registers
using the stock compiler and a temporary declaration. The compiled index
stream SHALL be verified against the actual target register and the complete
submitted XML before insertion under the canonical .3 key.

#### Scenario: Compile an information register index

- **WHEN** a caller supplies a changed, new, or empty whole index file
- **THEN** the packet contains the verified index stream and any separately requested changes

#### Scenario: Bind a partial package

- **WHEN** a caller binds a compiled partial review to the current repository snapshot
- **THEN** binding rechecks the affected native keys and compares each complete submitted index file against the compiled stream

#### Scenario: Verify allowed selectors

- **WHEN** an index references a field outside the target owner or a standard field unavailable in its mode
- **THEN** compilation rejects the corresponding whole file
