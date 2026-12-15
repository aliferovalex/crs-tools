## ADDED Requirements

### Requirement: Verified external data source adoption in CFE

CRS SHALL prepare a first adoption of an external data source from a verified
target CFE on a supported platform, keeping the native binding to the main
configuration and the generated type identities.

#### Scenario: An extension adopts an external data source

- **WHEN** the desired XML and a verified native donor contain the same adopted external data source
- **THEN** the packet registers the adopted owner in the root collection and carries its native body
- **AND** the existing root is the only object that needs a capture.

#### Scenario: An extension removes the adoption

- **WHEN** the complete target removes the adopted source
- **THEN** the packet retires the adopted identity and updates the root registration
- **AND** CRS rejects the removal if the target retains an incoming reference to the removed source.
