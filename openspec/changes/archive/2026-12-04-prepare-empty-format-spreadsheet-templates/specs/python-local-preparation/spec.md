## ADDED Requirements

### Requirement: Prepare whole changes to witnessed empty-format spreadsheets

CRS SHALL use whole template XML and verified reverse export to prepare and validate changes to the witnessed empty-format spreadsheet layout. The outgoing native stream SHALL contain the empty format table compiled from the submitted XML.

#### Scenario: The cell content of the spreadsheet is edited

- **WHEN** addressed, partial or complete preparation receives a whole valid target template whose format table is empty
- **THEN** the packet preserves the owner and unrelated streams and carries the compiled spreadsheet with the edited cell content
- **AND** full reverse export verifies the submitted template without any temporary format

#### Scenario: Reverse export emits the standard blank row

- **WHEN** Designer and the compiler represent an empty row collection as a single empty row starting at index zero in an unformatted spreadsheet template
- **THEN** CRS accepts that placeholder as equivalent to an omitted row collection during whole XML comparison
- **AND** CRS compares other rows, cell contents, formatting and dimensions strictly
