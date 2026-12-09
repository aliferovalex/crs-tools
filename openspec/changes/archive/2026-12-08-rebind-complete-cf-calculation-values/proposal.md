## Why

The complete CF route can compile an edited calculation predefined resource,
but a provider-only edit leaves the previous UUID in a dependent plan. The
final integrity check rejects the package. Extension compilation already
handles this case with the native plan and item identities.

## What Changes

- Discover referenced calculation UUID replacements in the complete XML tree.
- Compile affected resources with their providers using the scoped CF route.
- Reuse the calculation table proof and retain unchanged neighboring records.
