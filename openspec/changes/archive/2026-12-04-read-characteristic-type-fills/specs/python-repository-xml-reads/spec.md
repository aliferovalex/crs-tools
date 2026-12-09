## ADDED Requirements

### Requirement: Read nonempty ValueType fills in characteristic-type charts

CRS SHALL recover a verified nonempty TypeDescription in the ValueType standard attribute of a chart of characteristic types when stock export refuses the declaration. Recovery SHALL render the native pattern in the same versioned compiler context, preserve the chart's actual type and preserve the original source versions.

#### Scenario: The ValueType fill has its own type pattern

- **WHEN** a recognized nonempty ValueType fill differs from the chart's own type pattern
- **THEN** the complete XML contains both type descriptions in their original positions
- **AND** their references resolve in the verified compiler context
