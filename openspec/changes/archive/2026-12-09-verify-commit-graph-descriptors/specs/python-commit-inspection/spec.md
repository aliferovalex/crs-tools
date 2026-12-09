## ADDED Requirements

### Requirement: Check the target graph and reviewed removals before capture

Strict inspection SHALL verify the binary graph's target descriptors, parent map and object presence against the reviewed request and removals. It SHALL preserve the graph entries for verified unchanged forms intentionally omitted from the request.

#### Scenario: An object record agrees with the plan and the graph does not

- **WHEN** a graph descriptor or parent binding differs from the reviewed data
- **THEN** inspection SHALL report the object and field and stop before capture

#### Scenario: The graph marks an unexpected object as absent

- **WHEN** an absent UUID is not approved for removal or a reviewed removal is missing from the presence map
- **THEN** inspection SHALL report the UUID and stop before capture

#### Scenario: A retained form is present only in the graph

- **WHEN** the approved packet declares verified implicit form retention
- **THEN** inspection SHALL expect its graph descriptor without requiring a request entry or a written record
