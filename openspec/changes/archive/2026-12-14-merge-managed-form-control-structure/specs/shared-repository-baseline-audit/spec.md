## ADDED Requirements

### Requirement: Reconcile managed form control hierarchy during task updates

For managed CF and CFE layouts workspace.update SHALL combine independent additions, deletions, reorders and moves within the active ChildItems tree with compatible edits on both sides. Matching SHALL require unambiguous control identities and verified ordering. The existing preview, auto_merged, conflicts and staging contracts SHALL apply. The operation SHALL NOT write to 1C.

#### Scenario: Compatible tree changes

- **WHEN** independent controls are inserted, deleted or repositioned and the resulting parent and order can be verified
- **THEN** the resulting form SHALL contain each surviving control exactly once at the resolved location
- **AND** an independent property change to a moved control SHALL follow that control without modifying inherited BaseForm

#### Scenario: Competing structural edits

- **WHEN** deletion competes with an edit or move, identities collide, destinations disagree, a cycle appears or ordering is ambiguous
- **THEN** the entire task update SHALL be blocked without rewriting the task files, index or branch
- **AND** the operation SHALL never silently renumber controls or use a text merge
