## Why

Designer can adopt an existing template and store a whole override in the extension. ibcmd-rs 0.9.0 rejects the native declaration because it does not recognize the override property. CRS also excludes adopted templates from the verified stored-resource lifecycle.

## What Changes

- Recover the known declaration property during reverse export while retaining the compiler's full template resource.
- Prepare common and nested template adoption, whole resource changes and removal from a verified target CFE.
- Verify the source UUID, owner registration, native type and presence of the override stream on both sides.
