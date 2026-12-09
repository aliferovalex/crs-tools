## ADDED Requirements

### Requirement: Validate counted registrations when there are no pairs

For a verified property envelope that supports a counted extension
registration block, CRS SHALL use the registration marker to require the
count and terminator checks even when the common block has nine fields.

#### Scenario: An extension starts with no registrations

- **WHEN** a common block has the registration marker, a zero count and a valid terminator
- **THEN** CRS accepts the block and continues to verify the identity and version

#### Scenario: All pairs are missing from a counted block

- **WHEN** a common block has the registration marker and no pairs but declares a positive count
- **THEN** `changes.plan` rejects it before producing a ready plan
