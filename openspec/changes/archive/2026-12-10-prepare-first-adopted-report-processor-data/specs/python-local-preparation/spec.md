## ADDED Requirements

### Requirement: Prepare embedded adoptions of a first adopted report or data processor

CRS SHALL prepare adopted attributes, tables and columns of a newly adopted report or data processor using their verified main CF declarations. CRS SHALL preserve native inherited values, declared extension IDs and local rows, and verify the resulting CFE by reverse export.

#### Scenario: An adopted table has an adopted and a local column

- **WHEN** a new adopted report or processor declares an adopted attribute and an adopted table with both kinds of columns
- **THEN** its bound native rows use the verified data from the matching main owner
- **AND** the compiled package retains the target row order and local column
