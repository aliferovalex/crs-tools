## ADDED Requirements

### Requirement: Preserve a stored object's identity at a retired sibling's destination
Preparation SHALL use the continuing object's verified source for a move to a deleted sibling's path. It SHALL preserve the distinction between removal, relocation and creation in the package and review.

#### Scenario: An existing form takes a retired form's name
- **WHEN** a whole parent registration retires one stored form and the target binds its name to a surviving sibling UUID
- **THEN** the preparation removes the retired identity, compares the layout against the moving form's source, and preserves the destination through baseline advance

#### Scenario: A temporary CFE name avoids a collision
- **WHEN** the projection for a CFE rename would conflict with a verified removed sibling
- **THEN** the temporary name remains outside the final metadata, registration and user-visible file moves, and the original source identities remain subject to capture and dependency checks

#### Scenario: Ownership remains contested
- **WHEN** there is no verified retirement or multiple competing bindings for a single destination
- **THEN** the preparation rejects the disputed change instead of discarding a live owner's file
