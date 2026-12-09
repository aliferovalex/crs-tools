## ADDED Requirements

### Requirement: Verify incoming native default role assignments

When a verified incoming repository generation changes DefaultRoles in an opaque configuration root, partial baseline advancement SHALL validate the ordered role UUIDs and the companion scalar against the source and received native bodies and root registrations. It SHALL preserve the existing verification of received bodies against submitted receipts.

#### Scenario: An independently received revision alters default roles

- **WHEN** an independently received root changes only verified stored registrations or verified default role fields
- **THEN** the partial refresh accepts the exact received root and records the before and after role assignments when they differ

#### Scenario: An invalid reference or unrelated native field also changes

- **WHEN** a referenced UUID is not a registered role, the scalar does not match the ordered list, or unrelated native bytes differ
- **THEN** advancement rejects the received root and retains the current partial baseline
