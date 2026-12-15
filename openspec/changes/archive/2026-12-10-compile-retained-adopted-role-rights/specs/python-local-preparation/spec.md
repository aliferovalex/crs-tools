## ADDED Requirements

### Requirement: Compile visible permissions in a retained adopted role

For a retained adopted role with a source rights stream, CRS SHALL use the normal compiler for visible permission edits and preserve the source native envelope, verified selectors, right inventory, hidden denials and restriction matrices. The resulting CFE MUST reverse export to the complete requested XML and pass standard package validation.

#### Scenario: An existing permission switches between explicit allow and inheritance

- **WHEN** an edit switches an existing right between explicit allow and inheritance and the verified selectors and restrictions are stable
- **THEN** CRS SHALL preserve the native table and change the corresponding state
- **AND** preparation SHALL allow the same edit alongside verified changes of other CFE objects

#### Scenario: The compiler output cannot be matched to the native rights table

- **WHEN** the compiled rights change selectors, introduce unverified rights, change a hidden denial or alter a restriction matrix
- **THEN** CRS SHALL refuse to recover the compiled stream from the source table
