## ADDED Requirements

### Requirement: Scope existing addressed content to reviewed objects
For an addressed edit of existing content without structural changes, preparation SHALL derive the binary descriptor, parent and presence sets from the same verified objects as the requested RPC list. Additional metadata read for compilation SHALL NOT implicitly expand the graph or capture set.

#### Scenario: Explicit module removal with a form edit
- **WHEN** an existing owner loses modules while an existing form receives a module change and the source context contains unrelated objects
- **THEN** the packet graph and request SHALL include just the owner and form
- **AND** strict planning SHALL verify the retained sibling streams, native references and reviewed descriptors before capture

#### Scenario: A graph has an unreviewed descriptor
- **WHEN** a graph contains an additional object without a corresponding request or an explicit retained-object proof
- **THEN** strict inspection SHALL continue to reject the packet
