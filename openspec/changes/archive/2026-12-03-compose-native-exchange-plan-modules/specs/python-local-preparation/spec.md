## MODIFIED Requirements

### Requirement: Prepare an addressed ExchangePlan resource without its owner XML

The addressed lifecycle SHALL accept whole Content.xml at the canonical path of an existing ExchangePlan when its owner declaration cannot be exported and its native ownership is verified. It SHALL also accept its canonical ObjectModule.bsl and ManagerModule.bsl in the same submission.

#### Scenario: Compile content for a native plan

- **WHEN** the caller submits whole Content.xml for a verified native ExchangePlan
- **THEN** the packet contains only the effective content stream update for that plan, preserving the original native owner body and unrelated streams
- **AND** a scoped reverse export verifies the whole target file and supplies a diff against the prior content

#### Scenario: Add the first content stream

- **WHEN** a verified existing plan has no content stream and receives a nonempty whole Content.xml
- **THEN** the packet creates that stream while preserving the original native body
- **AND** an empty file for the same absent slot is a no-op

#### Scenario: Compile whole modules with the plan content

- **WHEN** the caller submits canonical whole modules with Content.xml
- **THEN** CRS verifies each compiled BSL against its whole target file and publishes at most one local packet with all effective stream changes
- **AND** the packet preserves existing non-text module companions and every unsubmitted stream

#### Scenario: Same content or competing inputs

- **WHEN** the submitted whole files are unchanged
- **THEN** no packet is created
- **AND WHEN** the path, native identity, participant or output does not match, or another input competes for the same addressed operation
- **THEN** the fallback does not publish a packet
