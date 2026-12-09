## ADDED Requirements

### Requirement: Verify addressed edits to predefined accounts with subkonto

CRS SHALL verify a whole-file addressed change of predefined accounts using the same proven empty collection equivalence as complete preparation. A resource-only update SHALL preserve the native chart declaration and the unselected records.

#### Scenario: Assign or change a subkonto on a predefined account

- **WHEN** the developer submits an updated whole Predefined.xml with a resolved subkonto and turnover flag
- **THEN** the source and target compiler context use the version-bound predefined resource of the referenced chart of characteristic types
- **AND** the prepared account stream retains the supplied reference and turnover value in the verified round trip
