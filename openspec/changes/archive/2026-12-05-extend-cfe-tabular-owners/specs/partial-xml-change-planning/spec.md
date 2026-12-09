## ADDED Requirements

### Requirement: Extension CFE preparation uses the shared native tabular profiles

CRS SHALL prepare compiler-verified table collection edits in own extension objects when the owner schema and native tabular profile identify the collection. It SHALL preserve unrelated streams and declarations, verify the nested feature UUIDs and reconcile the repository graph.

#### Scenario: An existing own owner receives a whole table declaration

- **WHEN** ibcmd-rs compiles a whole business process, task, exchange plan or chart declaration with a table and nested attributes
- **THEN** the packet adds those nested features to the owner and preserves its other registrations and streams

#### Scenario: Nested data changes in an existing table

- **WHEN** attributes are edited, retained or removed inside a verified table declaration
- **THEN** CRS preserves surviving identities and verifies the native changes and final dependencies
- **AND** a retained verified reference to a removed identity blocks the packet
