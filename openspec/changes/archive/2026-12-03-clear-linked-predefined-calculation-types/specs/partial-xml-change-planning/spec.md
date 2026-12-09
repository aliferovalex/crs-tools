## ADDED Requirements

### Requirement: Clear opaque calculation plan predefined data by explicit whole-file replacement

CRS SHALL prepare an explicit empty `Predefined.xml` replacement of a verified native calculation plan stream in addressed and partial preparation. If the compiler omits the nonempty source XML, preparation SHALL bind the source owner, stream version and hash, then verify the target independently. A compiler-produced empty rowset SHALL be recognized only from its validated empty row list and measured native envelope. Nonempty rows SHALL continue to require valid identities and links.

#### Scenario: Remove all calculation types from an opaque stream

- **WHEN** a caller supplies a valid empty whole predefined calculation file for a plan with existing base, leading or displaced links
- **THEN** the packet contains a verified empty stream and preserves the chart's native declaration and unselected records
- **AND** the cleared values and links are absent from the compiled resource
