## MODIFIED Requirements

### Requirement: Compile visible permissions in a retained adopted role

CRS SHALL apply compiled visible permissions and verified restriction matrices to the retained adopted role, preserving its native envelope, selectors, right inventory, hidden denials and unchanged restrictions. The resulting CFE MUST reverse export to the complete requested XML and pass standard package validation.

#### Scenario: An existing permission switches between explicit allow and inheritance

- **WHEN** an edit switches an existing right between explicit allow and inheritance and the verified selectors and restrictions are stable
- **THEN** CRS SHALL preserve the native table and change the corresponding state
- **AND** preparation SHALL allow the same edit alongside verified changes of other CFE objects

#### Scenario: A readable restriction is added, edited or cleared

- **WHEN** the compiled resource adds, edits or clears a readable matrix on a verified explicit allow
- **THEN** CRS SHALL use the compiler matrix and preserve the other native rights and restrictions
- **AND** the revised stream SHALL match the complete requested XML and the native graph

#### Scenario: The compiler output cannot be matched to the native rights table

- **WHEN** the compiled rights change object selectors, introduce unverified rights, change a hidden denial or alter an unverified restriction matrix
- **THEN** CRS SHALL refuse to recover the compiled stream from the source table
