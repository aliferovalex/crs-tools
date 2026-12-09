## Why

Replacing a top-level role under the same name through Configuration.Children.json leaves the original role UUID in the native DefaultRoles property. The final reference guard rejects a package that would otherwise correctly replace the role. The full Configuration.xml workflow already compiles the corresponding references.

## What Changes

- Resolve existing default roles from the pinned native configuration and match an assigned removed role to a newly declared role with the same 1C name.
- Compile the replacement references in ibcmd-rs and retain the ordering and unrelated native root data.
- Support both the addressed CLI workflow and partial XML baselines. Show the default role identity changes in the review and diff.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`: rebind existing default role references when a native root collection plan replaces the referenced declaration.
