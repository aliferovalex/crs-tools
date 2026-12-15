## ADDED Requirements

### Requirement: Compiler-independent native record operations
The native record layer SHALL support inspection, selective reads and replacement for CF and CFE without importing the compiler adapter. It SHALL preserve packed bytes of untouched members, enforce the active resource policy and validate source and replacement proofs.

#### Scenario: Main and extension containers with different offsets
- **WHEN** a caller supplies a CF or CFE with the corresponding service record set and writes a narrow update with 32-bit or 64-bit offsets
- **THEN** the resulting container retains the required service records and the exact packed bytes and stream hashes of all untouched records

#### Scenario: Direct access without compilation
- **WHEN** an independent caller reads or replaces a packed member
- **THEN** no import of the compiler adapter or compiler invocation is required

#### Scenario: Inconsistent input
- **WHEN** a source fingerprint changes, a required record would be lost or the configured record budget is exceeded
- **THEN** the operation fails without reporting a verified result
