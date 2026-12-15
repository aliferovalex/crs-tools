## ADDED Requirements

### Requirement: Managed form reference crossings independent of row indices
CRS SHALL derive strong dependencies of a managed form from verified native reference crossings, including a main object separate from the form parent. Presence of an index SHALL NOT determine whether the reference target is included.

#### Scenario: Dereference the same catalog in several controls
- **WHEN** a managed form reads a catalog field through a document attribute, a tabular column or an indexed row of that column
- **THEN** a verified crossing SHALL retain the same strong catalog dependency in all cases and the native chain SHALL match the requested field and any row index

#### Scenario: Remove the last crossing
- **WHEN** the form now binds only to the reference itself and has no other link to the catalog
- **THEN** the former strong dependency on the catalog SHALL be removed and the main document and parent links SHALL remain

#### Scenario: Self reference on a stationary owner
- **WHEN** the registered owner XML is unavailable and a native self-reference leads to a verified field of that same owner
- **THEN** the compiler context SHALL preserve the full native path without adding writes to the owner or inferring a different target
