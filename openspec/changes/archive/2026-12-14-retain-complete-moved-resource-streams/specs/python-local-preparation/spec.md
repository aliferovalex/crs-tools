## ADDED Requirements

### Requirement: Complete preparation preserves equivalent moved compound resources

CRS SHALL preserve the native bytes and version of a moved compound resource when its stable owner, stream binding and entire equivalent file set prove retention safe without reference rebinding. It SHALL still verify the final exported tree.

#### Scenario: Pure swap with normalized compiler output
- **WHEN** two owners exchange names and the compiler normalizes otherwise equivalent resource definitions
- **THEN** the package preserves both original compound streams and their versions

#### Scenario: A single bundle changes
- **WHEN** one of the moved bundles replaces an import
- **THEN** its verified replacement is submitted and the other unchanged stream is preserved
