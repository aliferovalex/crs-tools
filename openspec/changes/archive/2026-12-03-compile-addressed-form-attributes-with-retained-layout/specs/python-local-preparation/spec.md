## ADDED Requirements

### Requirement: Prepare addressable form attributes with retained native visual layout

When only the attributes of a whole existing managed form change, addressed preparation MAY compile its attribute table in a temporary source without the unchanged visual layout. It SHALL keep the native visual and service sections, prove stable stored ownership and attribute identities, and verify the complete resulting XML/BSL before assembling a packet.

#### Scenario: An existing form uses a standard calculation table column

- **WHEN** a whole addressed `Form.xml` adds a local attribute and retains a visual layout that ibcmd-rs cannot rebuild without a base
- **THEN** preparation can use the compiler-generated attribute table and the original visual layout in one form stream
- **AND** preparation verifies the requested module, complete layout and resulting references

#### Scenario: Visual content also changed

- **WHEN** the visual layout has a material difference
- **THEN** the attribute-only reconstruction cannot authorize keeping the original visual content
