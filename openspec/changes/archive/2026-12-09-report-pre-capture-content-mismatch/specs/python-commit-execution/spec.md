## ADDED Requirements

### Requirement: Preserve diagnostics for invalid approved packet content

When strict inspection rejects an approved object's native body or an active
stream before capture, execution SHALL record the affected object UUID and
proof field in its result. For a stream it SHALL also record the stream name.

#### Scenario: An approved artifact includes an inconsistent content proof

- **WHEN** the approved packet and its local files match their sealed checksums
- **AND** the written body or active stream differs from the content proof
- **THEN** execution records the mismatch as a preflight failure
- **AND** changes.status exposes the saved object, field and applicable stream name
- **AND** execution sends no capture or commit request
