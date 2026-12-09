## ADDED Requirements

### Requirement: Preserve repeated localized entries during supported inline metadata compilation

CRS SHALL preserve repeated localized entries in a verified inline attribute or tabular section when the requested owner edit can be compiled with its required context.

#### Scenario: A whole declaration edits a repeated-language inline field

- **WHEN** the owner is compiled for preparation
- **THEN** reverse export verifies the complete target including the original order of every repeated-language list.
