## ADDED Requirements

### Requirement: Extension CFE preparation uses the shared graph path for more own inline collections

CRS SHALL prepare compiler-verified attribute and tabular changes in own reports and data processors, and dimension, resource and attribute changes in own information, accumulation, accounting and calculation registers. It SHALL preserve unrelated streams and verify the feature graph against the owner's schema and native layout.

#### Scenario: An existing report and data processor receive table data declarations

- **WHEN** ibcmd-rs compiles and exports whole declarations containing added nested identities
- **THEN** the packet includes those features in the two owner descriptors and retains their unmodified native streams

#### Scenario: An existing register changes its fields

- **WHEN** a whole verified declaration adds, updates or removes supported data fields
- **THEN** CRS synchronizes the feature and dependency graph while preserving stored child identities
- **AND** a retained verified reference to a removed field blocks the packet

#### Scenario: An existing register uses a chart

- **WHEN** data fields change in a verified accounting or calculation register declaration
- **THEN** the packet preserves the feature UUIDs of retained fields and the link to the corresponding chart
