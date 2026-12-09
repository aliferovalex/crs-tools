## ADDED Requirements

### Requirement: Preserve verified calculation links on predefined item rename

Complete XML preparation SHALL resolve retained Base, Leading and Displaced references to a renamed predefined item using verified identities of the source row, referenced plan and referenced item. CRS SHALL preserve the unchanged consumer stream when the change affects only a referenced name.

#### Scenario: An existing plan refers to a renamed item in the same or another plan

- **WHEN** the referenced plan and item retain their UUIDs and the native link is confirmed
- **THEN** preparation uses the current XML name, preserves the unchanged consumer stream and verifies any separately edited resource against the expected XML
