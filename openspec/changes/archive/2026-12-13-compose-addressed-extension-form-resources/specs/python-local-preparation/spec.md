## ADDED Requirements

### Requirement: Grouped addressed managed form streams in extensions
Addressed preparation SHALL accept an existing own managed form alongside other supported resources on one pinned extension revision. It SHALL preserve an omitted layout or module of that stream and validate the form owner, native dependencies and complete stream against the verified target before publishing a package.

#### Scenario: Supplied form follows a renamed value
- **WHEN** an existing form differs only by a proven new spelling of a stable predefined value
- **THEN** review exposes the submitted difference and the form stays outside the native write and capture sets

#### Scenario: A real layout or module edit accompanies another resource
- **WHEN** an addressed group includes edits to a form layout or its embedded module
- **THEN** the packet contains one complete updated form stream, preserves omitted content and includes its owner in the plan

#### Scenario: A module edit accompanies a changed value identity
- **WHEN** a module edit and a replacement of an existing named value change the same form stream without changing its layout XML
- **THEN** preparation verifies the exact named value substitutions and module contents and refuses any other change to the native layout

#### Scenario: Unproven form input
- **WHEN** a source link or ownership proof is inconsistent, or a required native stream is missing
- **THEN** preparation refuses to produce a packet
