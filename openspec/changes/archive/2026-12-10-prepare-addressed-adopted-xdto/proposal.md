## Why

Addressed XML reading currently asks the compiler to discover an adopted
XDTO package as ordinary CF metadata and reports it missing. A complete CFE
already exports the package and prepares whole schema changes.

## What Changes

Use the scoped CFE route for an existing adopted XDTO. Reuse it for
addressed preparation of a submitted schema, preserving the original
declaration and dependencies.
