## ADDED Requirements

### Requirement: Rebind default roles during native root replacements

When Configuration.Children.json replaces a registered default role with a newly declared role of the same unambiguous metadata name, addressed and partial preparation SHALL bind the native DefaultRoles property to the new UUID. It SHALL obtain replacement entry bytes from ibcmd-rs, preserve the order and retained role references, and update the companion scalar if the first role changes.

#### Scenario: Replace registered default roles with a whole declaration

- **WHEN** a caller removes one or more assigned role UUIDs in the native root collection plan and adds whole role XML declarations of the same respective names
- **THEN** the packet links those positions to the replacement UUIDs and the review shows each old and new identity
- **AND** unchanged default role entries, unrelated properties and root streams retain their source content

#### Scenario: Remove an assigned default role without a replacement

- **WHEN** the collection plan removes an assigned role without an unambiguous same-name new declaration
- **THEN** preparation refuses to publish a packet that would leave a dangling reference

### Requirement: Verify exact root bytes during native default role replacement

The final native root SHALL verify against the pinned source outside the approved registration and reference edits.

#### Scenario: Reject changed native reference or unrelated root bytes

- **WHEN** the compiled or reviewed UUID order, its companion scalar, or bytes outside the authorized edits differ from the derived plan
- **THEN** preparation refuses to publish the packet
