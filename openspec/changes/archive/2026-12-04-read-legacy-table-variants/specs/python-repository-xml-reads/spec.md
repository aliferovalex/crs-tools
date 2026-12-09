## ADDED Requirements

### Requirement: Preserve measured visibility and search records in native tables

CRS SHALL preserve explicit visibility and verified search decorations when exporting a table from a supported native form.

#### Scenario: An older table has an explicit visibility record

- **WHEN** a revision 70 table has the measured visibility record
- **THEN** the complete Form.xml retains its columns, properties and bindings after stock export

#### Scenario: Search decorations already use revision 6

- **WHEN** a revision 73 table contains verified revision 6 search decorations
- **THEN** the exported form retains the visible search controls and their correct links

#### Scenario: A source property cannot be verified in XML

- **WHEN** the projection loses a verified native property
- **THEN** CRS does not publish the resulting XML as a complete form
