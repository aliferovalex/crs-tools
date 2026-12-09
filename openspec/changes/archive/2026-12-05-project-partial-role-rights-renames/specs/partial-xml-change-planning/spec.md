## ADDED Requirements

### Requirement: Partial role edits resolve preserved selectors after a stable rename

When a partial XML submission edits Rights.xml alongside a stable-UUID rename, CRS SHALL resolve unchanged typed selectors against the new name using verified source XML and native bindings. It SHALL preserve explicit Rights.xml changes and verify the effective XML against the compiled CF.

#### Scenario: An inline resource rename accompanies an edited role condition

- **WHEN** a whole Rights.xml still selects the old resource name and edits a condition for that resource
- **THEN** the packet contains the new condition against the same resource UUID and preparation leaves the working file intact

#### Scenario: The workspace has no Rights.xml

- **WHEN** only the resource is renamed and Rights.xml is absent from the sparse workspace
- **THEN** the matching unchanged role stream keeps its native version and the refreshed baseline records the new readable name

#### Scenario: An edited rights stream has an unavailable role declaration

- **WHEN** the role stream has a verified XML export and the role declaration is unavailable
- **THEN** the packet preserves the role body and applies the edited rights against the verified target UUIDs

### Requirement: Partial promotion verifies and applies projected role XML

CRS SHALL bind original and effective projected Rights.xml to the local review. On confirmation, CRS SHALL verify the effective file and update its working copy only if the submitted file still matches.

#### Scenario: A user edits the role after preparation

- **WHEN** Rights.xml differs from both the original submission and confirmed XML
- **THEN** CRS reports a workspace conflict and preserves the later edit
- **AND** recovery uses the original submitted Rights.xml as the merge base
