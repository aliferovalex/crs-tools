## Why

CF cache inspection and CFE reconstruction import the compiler adapter even when they only need native record access. This ties preservation of packed data and revision-six versions to XML compilation. A separate record layer lets both preparation routes use the same validated I/O without loading the adapter.

## What Changes

- Extract the CF and CFE record primitives above the existing low-level container reader.
- Migrate record readers, writers, fixtures and test doubles to the same module.
- Keep process invocation, XML handling, version selection and compilation in their existing layers.

## Impact

Internal Python imports and documentation. No CLI, MCP, repository protocol or native byte format change.
