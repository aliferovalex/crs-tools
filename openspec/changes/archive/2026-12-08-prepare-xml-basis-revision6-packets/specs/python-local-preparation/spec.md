## ADDED Requirements

### Requirement: Prepare and bind XML-basis packages with revision 6 tokens

Full and partial XML preparation SHALL keep the native repository versions through source validation, packet assembly and baseline receipts. Existing objects SHALL use the native revision of their source. New objects SHALL inherit the source root version rule. An active revision 6 stream SHALL use the SHA-1 of its exact packed bytes in the header and external stream list.

#### Scenario: An existing module is edited from either XML baseline

- **WHEN** ibcmd-rs compiles a reviewed whole module from a baseline bound to revision 6 metadata
- **THEN** the packet SHALL include the version derived from the exact packed bytes and preserve all versions of unchanged streams
- **AND** the receipt SHALL keep all twenty bytes of the expected versions

#### Scenario: A partial structural package adds a module to an existing owner

- **WHEN** preparation verifies a new module stream and its native ownership in a revision 6 baseline
- **THEN** the packet and receipt SHALL agree on the new stream version and the other native versions of its owner
