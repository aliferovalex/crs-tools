## MODIFIED Requirements

### Requirement: Project verified composite type ordering after CFE replacement

CRS SHALL project the compiler order of verified generated reference alternatives in an unchanged CFE declaration when same-name replacement changes their TypeIds. It SHALL preserve the native parameters of supported primitive alternatives in the same type description and verify permutations of supported generated type sets with the same native comparison.

#### Scenario: A replacement TypeId changes relative order within a composite field

- **WHEN** a retained field declares the same verified generated references and a replacement moves one variant in canonical TypeId order
- **THEN** CRS compiles a temporary XML projection with those alternatives in the verified target order
- **AND** the original XML and field identity stay intact and only the allowed native alternatives and other approved slots can differ

#### Scenario: A replacement reference crosses a qualified primitive alternative

- **WHEN** a retained field mixes a verified generated reference and supported primitives and the new TypeId crosses a primitive's compiler sort key
- **THEN** CRS projects the changed order and verifies the native permutation without changing primitive parameters
- **AND** the original declaration, qualifiers and field identity stay intact

#### Scenario: A generated TypeSet crosses a supported primitive alternative

- **WHEN** a retained declaration uses a generated type set and a replacement gives it a TypeId on the other side of a primitive sort key
- **THEN** CRS verifies the new owner and exact permutation of its native type alternatives and preserves the primitive and declaration identity
- **AND** the checked working XML continues to name the same set and primitive
