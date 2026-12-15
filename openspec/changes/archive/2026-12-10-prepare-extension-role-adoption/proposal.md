## Why

CRS can prepare a rights change for an existing adopted role, but the same verified CFE cannot register the role for the first time or remove its registration. An adopted role with a complete rights resource should use the existing lifecycle operations for a root object.

## What Changes

- Allow first registration and removal of a verified adopted role through complete CFE preparation, with or without a rights stream.
- Route the addition and removal of the rights stream on a retained role through resource verification.
- Verify the source role UUID, property state, rights stream and metadata links before writing the new registration into a package.
- Keep the existing rules for retained references when a role is removed.
