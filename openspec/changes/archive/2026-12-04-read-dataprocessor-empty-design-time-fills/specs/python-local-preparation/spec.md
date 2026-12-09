## ADDED Requirements

### Requirement: Prepare changes retaining a verified DataProcessor fill value

CRS SHALL prepare supported whole-declaration edits that preserve a verified tabular all-zero DesignTimeRef without altering unrelated fields or generated identities.

#### Scenario: The owner comment is edited with a preserved empty reference

- **WHEN** a whole DataProcessor XML declaration changes the owner comment and retains a verified empty design-time reference in a tabular attribute
- **THEN** the local packet retains that native value and unchanged object features
- **AND** reverse export matches the requested whole declaration

#### Scenario: An empty reference is added to or cleared from a string column

- **WHEN** an addressed DataProcessor declaration changes a string tabular column between an undefined fill and an empty design-time reference
- **THEN** CRS uses the verified whole-declaration compiler path if the overlay ignores the change
- **AND** the local packet contains the requested fill and unchanged feature identities
