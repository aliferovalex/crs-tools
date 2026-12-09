## Why

ibcmd-rs 0.9.0 rejects a CFE CommonForm rename at a new path with the same UUID. Comparing a successful two-step reconstruction with the original showed that the common native name is the only semantic change in the form body and the root collection still registers the same UUID.

## What Changes

- Prepare renames of own extension common forms with a stable UUID.
- Compile accompanying layout changes through the existing CFE route and bind relocated files to their original UUID.
- Verify the final XML and send the new name in both the native body and its repository descriptor.
