## ADDED Requirements

### Requirement: Preserve verified aggregate dimension names in submitted CF resources

Partial and addressed CF preparation SHALL project the new name of a retained aggregate dimension only when pinned source material confirms the register, source aggregate row and dimension identities.

#### Scenario: Change a dimension name and an aggregate setting together

- **WHEN** submitted XML uses the former name and the native proof confirms the link
- **THEN** preparation uses the current name and preserves the dimension UUID
