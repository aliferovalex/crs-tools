## ADDED Requirements

### Requirement: Prepare verified conditional appearance with an independent CF form edit

CRS SHALL prepare edits to existing managed forms from a complete XML baseline when supported conditional appearance can be preserved with verified native bindings. It SHALL compile the projected whole layout and any embedded BSL and verify the whole target export before assembling a packet.

#### Scenario: An existing rule, layout and independent attribute change together

- **WHEN** a managed form changes a verified AccountType operand, layout, and an independent attribute with optional embedded BSL changes
- **THEN** the packet contains one changed form stream with the submitted edits and the original conditional bindings
