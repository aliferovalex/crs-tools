## ADDED Requirements

### Requirement: Prepare verified tabular section indexes as part of the whole resource

CRS SHALL bind an index to the proven native UUID of its owner table or
tabular section. It SHALL resolve fields and standard codes within that
table, preserve both field groups, and verify the whole compiled resource.

#### Scenario: An owner has separate indexes for two tabular sections

- **WHEN** a whole index XML contains fields with the same names in two sections
- **THEN** the compiled resource uses the UUIDs of the fields from each selected section
- **AND** one stream preserves the requested order of all indexes and fields

#### Scenario: A field belongs to an unrelated table

- **WHEN** a native field UUID does not belong to the selected table
- **THEN** CRS rejects the resource before packaging it
