## Why

A historical declaration can reference a predefined item whose qualified
name still exists but now points to a different UUID. Restoring the file must
not silently pick up the newer value.

## What Changes

Check historical predefined identities against the final selected resource
files and the pinned current dependencies. When a referenced item was
replaced, allow a joint restore that returns its historical identity.
