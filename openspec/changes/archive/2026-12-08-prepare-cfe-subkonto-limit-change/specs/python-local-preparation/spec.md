## ADDED Requirements

### Requirement: Prepare a change of the subkonto limit in an existing CFE chart

For a verified own chart of accounts with a retained characteristic types
chart, CRS SHALL prepare a change between zero and a positive subkonto limit.
The chart identity SHALL be preserved and any submitted predefined data SHALL
use the native representation of the target limit.

#### Scenario: An existing chart enables or disables subkonto

- **WHEN** the requested CFE XML changes the limit between zero and a positive value
- **THEN** the packet contains the updated declaration and any necessary predefined stream update
- **AND** unchanged identities are preserved and the resulting CFE reverse export matches the requested XML
