## Why

Replacing a stored object under its original XML name can change a native reference in a surviving stream. Complete preparation already recompiles affected declarations. An unchanged Rights.xml can still retain the old object UUID in its native stream and block the packet.

## What Changes

- Discover retained structured streams with affected native references and verified complete target files.
- Compile those files in the same target context as the replacement and install only verified streams and their versions.
- Preserve unrelated records and enforce the existing complete XML and dependency checks before publication.

## Capabilities

- `complete-xml-change-planning`
