## ADDED Requirements

### Requirement: Retain predefined context for new addressed resource verification

When a whole submitted declaration or resource references existing predefined
values, addressed creation SHALL keep the pinned unchanged predefined stream
available to the final native verifier.

#### Scenario: Add a managed form referring to an existing catalog item

- **WHEN** a new managed form uses a predefined item from an unchanged owner
- **THEN** the final verifier resolves that value using the verified provider stream
- **AND** the packet includes the created form and its registration while the
  provider stream remains a retained dependency
