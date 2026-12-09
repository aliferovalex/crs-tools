## ADDED Requirements

### Requirement: Resolve dependencies on independently compiled external form owners

CRS SHALL prepare managed form renames of existing external tables or cubes together with a submitted subsystem declaration that includes those owners in the same partial configuration packet. The temporary compiler input SHALL use their verified native UUIDs and SHALL NOT overwrite native records outside the scoped changes.

#### Scenario: External form renames with a new subsystem

- **WHEN** managed forms owned by an external data source table and cube are renamed and a new subsystem includes both owners
- **THEN** the packet preserves the form UUIDs, binds subsystem membership to the verified table and cube UUIDs and preserves their unrelated native records
- **AND** reverse export and baseline promotion preserve the new form names and the subsystem's owner references
