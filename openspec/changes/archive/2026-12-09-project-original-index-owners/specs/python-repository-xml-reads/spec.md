## ADDED Requirements

### Requirement: Recover additional index export by the verified native table

CRS SHALL preserve the native version and ownership of a recovered index
resource. It SHALL accept a known index export failure only after independently
verifying the whole native resource. If the stock export resolves a field
in the wrong table scope, CRS SHALL use the native field names and refresh
the corresponding export index.

#### Scenario: The stock exporter cannot resolve a standard field

- **WHEN** the stock report cannot export a proven index stream
- **THEN** CRS recovers its XML from the verified owner and native selectors
- **AND** unrelated export failures remain visible
