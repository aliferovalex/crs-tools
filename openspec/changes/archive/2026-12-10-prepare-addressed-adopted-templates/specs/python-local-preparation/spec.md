## ADDED Requirements

### Requirement: Prepare an addressed change to an existing adopted extension template

CRS SHALL prepare a verified template declaration or whole-resource edit from addressed extension snapshots. It SHALL retain the existing adoption binding and validate complete resources and dependencies using the same rules as complete extension preparation.

#### Scenario: An addressed template resource is updated independently

- **WHEN** a whole submitted template resource and its existing dependency providers can be verified
- **THEN** the packet SHALL update the verified stream while retaining the original declaration

#### Scenario: The template declaration or override state changes

- **WHEN** a submitted declaration edits confirmed common properties or activates or clears its override
- **THEN** the packet SHALL include the verified body and only the required additions, changes or removals of resource streams
