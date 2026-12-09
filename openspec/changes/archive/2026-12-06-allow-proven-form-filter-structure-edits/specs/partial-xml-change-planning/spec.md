## MODIFIED Requirements

### Requirement: Prepare verified compound form conditional appearance

CRS SHALL prepare value and structure edits to verified compound filters for CF and CFE. It SHALL accept source-verified combinations of fields, operators and operand types, reuse the original native bindings in first-use order when rebuilding the table, and verify the whole target export.

#### Scenario: An existing nested filter compares more than one field

- **WHEN** a whole form XML changes allowed typed values in a verified filter with nested groups and existing native bindings
- **THEN** the packet preserves the complete group tree, unchanged comparisons and original binding chains and contains only the requested value changes in the rule settings

#### Scenario: A user reorganizes the verified comparisons

- **WHEN** a whole form XML regroups, reorders, adds or removes comparisons among already verified signatures
- **THEN** the packet contains the submitted tree and the original binding chains for the fields in first-use order without chains for removed fields
