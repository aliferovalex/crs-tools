## ADDED Requirements

### Requirement: Read witnessed spreadsheets with an empty format table

CRS SHALL export the whole XML of a spreadsheet template with the witnessed empty MOXCEL format table. CRS SHALL remove the temporary format only when no emitted field refers to it and bind the result to the original stream and version.

#### Scenario: An empty format table is rejected by the stock writer

- **WHEN** a bound spreadsheet stream has the witnessed empty layout and the stock compiler reports an incomplete format plan
- **THEN** CRS exports the whole asset via a verified temporary format entry
- **AND** the published template XML has an empty format table

#### Scenario: The temporary format could affect the document

- **WHEN** the emitted XML refers to the temporary format or the native slot is unverified
- **THEN** CRS leaves the export failure unresolved
