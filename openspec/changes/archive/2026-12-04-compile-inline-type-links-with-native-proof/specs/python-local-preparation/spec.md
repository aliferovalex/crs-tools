## ADDED Requirements

### Requirement: Prepare verified local inline type-link edits

CRS SHALL prepare verified type-link edits between direct or tabular attributes of the same Catalog or Document while retaining all unrelated native fields and repository relations.

#### Scenario: An existing declaration changes its local type link

- **WHEN** a whole submitted declaration adds, removes, retargets or changes the item of a supported local type link
- **THEN** CRS compiles the link using ibcmd-rs and verifies its native UUID path, item and owner before packaging.
- **AND** CRS checks the complete resulting XML and preserves dependencies and unchanged external stream versions.
