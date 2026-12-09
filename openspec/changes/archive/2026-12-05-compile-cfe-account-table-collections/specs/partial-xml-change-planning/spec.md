## ADDED Requirements

### Requirement: Extension preparation recovers an own chart of accounts table collection

CRS SHALL use compiler-produced table records to recover a whole declaration of an existing own chart of accounts when the stock CFE compiler cannot compile the table collection. CRS SHALL verify the result against the complete target CFE export and the current repository archive before preparing a packet.

#### Scenario: An existing own chart receives a table

- **WHEN** ibcmd-rs rejects the CFE update but successfully compiles the table through a verified temporary exchange plan
- **THEN** CRS preserves the chart's unrelated native fields and records, and carries the table and column identities to the resulting packet

#### Scenario: Recovery cannot reproduce the submitted files

- **WHEN** the compiled collection or final CFE export differs from the submitted declarations
- **THEN** CRS stops preparation without publishing a usable packet
