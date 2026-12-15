## ADDED Requirements

### Requirement: Reuse revision 6 packed streams without requesting target payloads

An addressed baseline experiment SHALL use the separately pinned target inventory to identify active stream owners and keys. It SHALL reuse a local packed record only when its SHA-1 equals the complete target stream token. It SHALL read unmatched streams and obtain independent evidence for target object bodies. It SHALL measure actual traffic and report the requested and returned keys for the optimized route.

#### Scenario: An active target stream matches a different repository's cache

- **WHEN** the pinned target advertises a revision 6 token and a locally retained stream at the verified owner and key hashes to that token
- **THEN** the optimized request and response omit that stream
- **AND** the assembled target baseline preserves the exact packed bytes and target token.

#### Scenario: A local candidate has a different packed hash

- **WHEN** the source candidate is missing or its SHA-1 differs from the target token
- **THEN** the experiment reads the stream from the target and verifies its hash before assembly.
