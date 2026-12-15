## ADDED Requirements

### Requirement: Refresh a native CF cache from verified streams of another repository

The CLI SHALL independently pin the source generation and target revision. It SHALL use only matching packed SHA-1 values advertised by revision 6 to reuse streams registered under the same object and stream key. It SHALL read required target bodies and unmatched streams, check the exact resulting inventory and publish the target cache generation only after rechecking the target revision.

#### Scenario: An independently pinned main configuration matches cached stream content

- **WHEN** a caller supplies a compatible main configuration cache and the target advertises matching full packed hashes
- **THEN** the CLI reads target bodies and unmatched streams and omits the verified streams from payload requests
- **AND** the published CF retains the exact cached packed stream bytes and is bound to the target revision.

#### Scenario: An existing target cache has a new version of a stream

- **WHEN** the normal target delta requires the stream and the independent source verifies its packed hash
- **THEN** the CLI uses the verified local stream and reads only the remaining target delta
- **AND** it preserves the normal target cache generation and revision checks.

#### Scenario: The target advertises matching revision 5 UUID tokens

- **WHEN** the cross-cache plan finds matching UUID tokens without target packed content hashes
- **THEN** the CLI reports candidates and zero verified reuse for those tokens
- **AND** plan-only inspection does not request bodies or streams, and initialization without verified matches leaves the target cache untouched.
