## Hypothesis

Common and nested adopted templates use the same property UUID, with state 0 for an inherited resource and 3 for a stored override. Both use a separate template stream referenced by the template object. A temporary projection can omit the property for ibcmd-rs export, then restore the verified state and native type without converting the resource. The existing adopted-object and structured-resource mechanisms should prepare the final packet.

The hypothesis fails if an export projection changes the template binding or its resource, or if Designer associates a different property, owner or stream with the override.

## Verification

Use a synthetic main configuration and an extension that adopts a common text template and a template of an adopted document. Load and apply the extension in Designer 8.5.1.1529, then compare native declarations, exports, and local packets and plans. Check the empty-resource state, active overrides, edits, removal, and an incompatible stream or reference.
