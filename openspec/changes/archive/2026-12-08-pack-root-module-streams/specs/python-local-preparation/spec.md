## ADDED Requirements

### Requirement: Pack standalone configuration modules by their verified native owner

For revision 6 on 8.3.27, CRS SHALL use the verified standalone module compression profile for configuration module streams. CRS SHALL match the slot against the General feature identified by the root body and declared by the repository descriptor.

#### Scenario: An addressed or XML-basis package changes a configuration module

- **WHEN** a whole module file compiles to a changed stream whose prefix is the verified General feature UUID
- **THEN** the packet SHALL pack the complete stream with the standalone module profile and use its actual packed SHA-1 in the header and externals
- **AND** preserved streams SHALL keep their original native versions

#### Scenario: Another contained feature has the same suffix

- **WHEN** a changed stream uses a suffix shared with a root module under a different contained feature
- **THEN** that suffix alone SHALL NOT select the standalone module profile
