## ADDED Requirements

### Requirement: Retain a verified unexportable historical resource

Historical restoration SHALL allow an unchanged native stream to be kept
when the compiler identifies it as unexportable by exact native key and
the two pinned snapshots prove the same version, native contents, owner
body and known non-structured ownership route. The remaining selected
files SHALL pass normal whole-file compiler verification.

#### Scenario: Another resource changes

- **WHEN** a selected object contains such a verified unchanged stream
  and the caller restores other supported files or resources
- **THEN** the packet preserves the unchanged stream at the same native version
- **AND** the review identifies the retained stream and SHA-256 of its payload
- **AND** the native owner body is unchanged

#### Scenario: Native equality or ownership cannot be proven

- **WHEN** a reported stream differs or its version, payload, owner body or
  supported ownership route cannot be proven to agree
- **THEN** preparation only proceeds if ordinary verified export succeeds
- **AND** it publishes no packet with unverified changes

#### Scenario: Inspect locally

- **WHEN** the historical preparation resolves or rejects a stream
- **THEN** it sends no capture, commit or history mutation requests
