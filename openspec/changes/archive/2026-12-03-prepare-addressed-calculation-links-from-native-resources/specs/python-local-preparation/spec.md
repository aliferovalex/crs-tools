## ADDED Requirements

### Requirement: Prepare addressed calculation link edits from a compiled resource

Addressed preparation SHALL accept a local `resource_cf` for a changed
whole predefined calculation types file on an existing plan. CRS SHALL
verify the donor root, plan identity and body, parse the selected native
resource, and verify the whole target XML and final references. It SHALL
publish only the intended selected changes without acquiring a complete
repository CF.

#### Scenario: An existing calculation item receives changed Base and Leading links

- **WHEN** a caller supplies the current addressed plan version, its whole target Predefined.xml and a matching compiled resource
- **THEN** the packet preserves the complete native links from the selected donor stream

#### Scenario: The donor still contains the original links

- **WHEN** the donor state differs from the submitted item links
- **THEN** preparation rejects the result before publishing a package

#### Scenario: A form edit accompanies the new calculation links

- **WHEN** a caller supplies matching resource_cf and form_cf in the same addressed preparation
- **THEN** the packet contains both verified native streams and the normal addressed reverse export verifies both targets
