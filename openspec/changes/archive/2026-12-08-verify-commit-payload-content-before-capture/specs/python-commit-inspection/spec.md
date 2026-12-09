## ADDED Requirements

### Requirement: Verify written packet content before capture

Strict commit inspection SHALL compare the native packet's written object inventory with the reviewed writes. It SHALL compare the SHA-256 of every decoded object body and every supplied active stream with the existing readback evidence before capture. The check SHALL use bounded, individual record reads and SHALL preserve the independent validation of packed stream versions.

#### Scenario: An object body or an active stream differs from the reviewed content

- **WHEN** a packet header and its packed stream versions match the reviewed values
- **AND** a written body or active stream has a different decoded SHA-256 from the review
- **THEN** local inspection SHALL report the object and field, including the stream key when applicable, before opening the repository session for planning
- **AND** the same mismatch SHALL prevent capture during commit execution

#### Scenario: The native packet has a different set of written objects

- **WHEN** the payload contains an extra object record or lacks a reviewed written record
- **THEN** strict inspection SHALL reject the packet before capture

#### Scenario: A stream is retained by version

- **WHEN** a stream is reviewed as retained and has no payload in the packet
- **THEN** strict inspection SHALL verify the retained native version and accept its absence from the payload
- **AND** post-placement readback SHALL still verify the repository result
