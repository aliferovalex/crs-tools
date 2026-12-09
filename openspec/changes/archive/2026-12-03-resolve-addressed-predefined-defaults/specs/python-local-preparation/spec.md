## ADDED Requirements

### Requirement: Resolve source predefined defaults in addressed declarations

Addressed preparation SHALL use pinned, verified owner streams to resolve
nonempty native predefined references in the original declaration, including
when the submitted XML removes the reference.

#### Scenario: Preserve the predefined reference during a neutral edit

- **WHEN** a whole declaration changes a property and preserves a predefined default
- **THEN** CRS verifies the original and new declaration with the referenced
  owner's native predefined stream
- **AND** the packet preserves the referenced owner and resource

#### Scenario: Change or remove the predefined default

- **WHEN** the submitted XML changes a default that previously named a predefined value
- **THEN** CRS verifies the old value as part of the diff and compiles the new default
- **AND** the source stream remains a compiler dependency unless separately edited

#### Scenario: Validate the owner and item identities

- **WHEN** a nonempty native value uses a generated type owned by a known
  related predefined owner
- **THEN** CRS binds the value to that owner's verified stream and validates
  the item UUID without reading unrelated streams
