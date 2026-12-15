## Why

Addressed CFE preparation currently interleaves input reads, name projections, resource binding, verification and assembly. Separately, reading a frozen file imports compilation and often creates an import cycle. Both concerns make it difficult to audit a package without understanding the compiler.

## What Changes

- Separate grouped resource input, checked source, write selection and assembly stages.
- Move the relative path and frozen input proofs below preparation and compilation.
- Preserve the CLI, MCP, packet and review contracts.

## Impact

Local organization of Python modules. Existing safety gates and supported operations stay in force.
