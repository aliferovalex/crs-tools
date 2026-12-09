## ADDED Requirements

### Requirement: Retain a relocated managed-form stream after reverse verification

Partial stored compilation SHALL retain the existing native stream and its version when a managed-form declaration follows a rename, its native identity is preserved, and reverse export of the original stream in the final configuration proves the whole layout and its module at the final paths. A stream selected for a native identity rebinding or an explicit replacement SHALL use its verified compilation route.

#### Scenario: An existing form follows a renamed document

- **WHEN** the original managed-form stream exports the submitted whole form layout and module under the renamed document
- **THEN** the packet preserves the original stream version and omits the stream payload
- **AND** the final reverse export validates the entire selected file set

#### Scenario: The form itself changes along with its path

- **WHEN** the original stream differs from the submitted form files after reverse export
- **THEN** the compiled stream is used for that form
- **AND** the final reverse export validates the actual resulting image
