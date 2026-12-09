## ADDED Requirements

### Requirement: Resolve custom style colors in conditional appearance

CRS SHALL prepare verified form conditional colors referring to a named
StyleItem of color type. CRS SHALL use the source declarations to read
existing native UUIDs and the target declarations to resolve the submitted
names. It SHALL preserve the conditional filter bindings and verify the
resulting form and native dependency graph.

#### Scenario: Retarget a conditional color to another StyleItem

- **GIVEN** a managed form whose conditional text or background color refers
  to a verified StyleItem
- **WHEN** a whole Form.xml refers to another verified StyleItem
- **THEN** the packet uses the target StyleItem UUID, and the complete XML
  exports its name

#### Scenario: A style reference has no verified owner

- **GIVEN** a style reference whose name or native UUID has no unique color
  declaration in its configuration context
- **WHEN** CRS attempts to resolve the style
- **THEN** it SHALL refuse to synthesize a replacement reference
