## ADDED Requirements

### Requirement: Addressed preparation projects retained filter criterion reference paths

Addressed preparation SHALL project the current readable paths of proven retained UUIDs in the filter criterion Content list and owned form selectors. Projection SHALL verify each source property, compose with typed declarations, and preserve explicit edits in the whole XML.

#### Scenario: An existing criterion still names a renamed field or owned form

- **WHEN** a caller renames a source field or an owned form whose original UUID is proven by the source criterion body
- **THEN** the effective criterion XML uses the retained UUID's current path and preserves separate criterion edits and unaffected form streams

#### Scenario: The caller selects another valid object

- **WHEN** a target property explicitly selects a different path
- **THEN** the path and its replacement UUID are preserved
