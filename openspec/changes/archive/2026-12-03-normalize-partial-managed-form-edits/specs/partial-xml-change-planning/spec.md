## ADDED Requirements

### Requirement: Preserve staged managed forms in partial resource edits

For a changed `Form.xml` submitted on a partial basis, CRS SHALL use whole-file-verified form staging when recompilation needs bootstrap. An opaque form rebuild SHALL stage both the source and target forms and verify that the source reproduces the original native stream before accepting the target. Only selected layouts SHALL be staged, and preparation SHALL preserve the submitted XML and any unchanged source module.

#### Scenario: An existing form adds a Boolean attribute and keeps its sparse module

- **WHEN** a partial edit submits a prefixed managed form with omitted layout properties and adds a Boolean attribute, while the unchanged form module is absent from the working directory
- **THEN** the compiled form stream contains the attribute, retains the native BSL and reproduces the whole authored layout

#### Scenario: An existing form declaration and its owner are opaque

- **WHEN** a partial edit submits a changed `Form.xml` for an opaque form with a readable layout and native stream
- **THEN** the temporary bootstrap stages the source and target XML using the same semantic checks
- **AND** preparation accepts only a verified replacement stream with the original native declaration and ownership
