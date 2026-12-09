## ADDED Requirements

### Requirement: Prepare an addressed ExchangePlan resource without its owner XML

The addressed lifecycle SHALL accept a standalone whole Content.xml at the canonical path of an existing ExchangePlan when its owner declaration cannot be exported and its native ownership is verified.

#### Scenario: Compile content for a native plan

- **WHEN** the caller submits whole Content.xml for a verified native ExchangePlan
- **THEN** the packet contains only the effective content stream update for that plan, preserving the original native owner body and unrelated streams
- **AND** a scoped reverse export verifies the whole target file and supplies a diff against the prior content

#### Scenario: Add the first content stream

- **WHEN** a verified existing plan has no content stream and receives a nonempty whole Content.xml
- **THEN** the packet creates that stream while preserving the original native body
- **AND** an empty file for the same absent slot is a no-op

#### Scenario: Same content or competing inputs

- **WHEN** the whole file is unchanged
- **THEN** no packet is created
- **AND WHEN** the path, native identity, participant or output does not match, or another input competes for the same addressed operation
- **THEN** the fallback does not publish a packet
