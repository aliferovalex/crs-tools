## ADDED Requirements

### Requirement: Read DataProcessor tabular fields with empty design-time references

When the stock exporter skips a DataProcessor declaration with a recognized tabular attribute layout and an all-zero DesignTimeRef, CRS SHALL recover the original XML semantics using temporary compiler input and verified owner, section and attribute identities.

#### Scenario: An empty design-time reference is stored on a string column

- **WHEN** ibcmd-rs omits a DataProcessor containing a string column with a zero owner and zero value DesignTimeRef
- **THEN** CRS returns the verified XML declaration with the empty typed value and the original source version
- **AND** referenced enumeration values and other properties are preserved

#### Scenario: An opaque declaration has no verified matching value

- **WHEN** the affected native slots or corresponding XML properties cannot be verified
- **THEN** CRS reports the declaration unavailable
