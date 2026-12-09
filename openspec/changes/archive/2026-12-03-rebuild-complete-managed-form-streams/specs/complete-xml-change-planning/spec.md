## ADDED Requirements

### Requirement: Rebuild selected managed form streams in complete preparation

When complete XML preparation needs a fallback and the remaining edits consist of existing selected managed form layouts and their embedded module files, CRS SHALL be able to compile those resources in a verified scoped context. CRS SHALL install only the selected form streams into the current native image and reverse-verify the complete submitted configuration.

#### Scenario: An existing form adds a Boolean attribute next to an unsupported unchanged layout

- **WHEN** a prefixed managed form adds a Boolean attribute and indexed load or overlay fails verification
- **THEN** the scoped build can produce the edited form stream while retaining the owning declaration and the unrelated form records byte for byte

#### Scenario: A form edit follows scoped preparation of other resources

- **WHEN** a complete change also prepares root properties or calculation resources in a scoped pass
- **THEN** the selected form streams can be rebuilt from the resulting native image without rewriting its already verified records
- **AND** the assembled result is checked against the complete target before any packet is produced

#### Scenario: An ordinary declaration remains pending alongside a form

- **WHEN** a scoped form-only fallback cannot cover the remaining changes and stock full bootstrap is attempted
- **THEN** the compiler receives semantically verified staged XML for the bound edited forms
- **AND** CRS verifies the original submitted files and final graph before preparing the packet
