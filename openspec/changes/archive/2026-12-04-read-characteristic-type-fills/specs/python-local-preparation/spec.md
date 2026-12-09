## ADDED Requirements

### Requirement: Prepare changes to verified ValueType fills

CRS SHALL use ibcmd-rs to compile supported whole declarations of characteristic-type charts containing a verified ValueType fill and SHALL verify the complete reverse export.

#### Scenario: A user changes the ValueType type description

- **WHEN** overlay does not reflect the requested TypeDescription
- **THEN** CRS uses the verified whole-declaration compiler path
- **AND** the resulting packet contains the requested fill without altering unrelated resources
