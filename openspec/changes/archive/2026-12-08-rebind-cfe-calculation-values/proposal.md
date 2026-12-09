## Why

Replacing a predefined calculation item UUID in an extension can leave
another plan's unchanged resource pointing at the old UUID. The resulting
CFE fails reverse export even though the target XML references the same
calculation item by name.

## What Changes

- Discover unchanged calculation resources using the affected native
  plan and item identities.
- Include these resources in the existing scoped compilation.
- Verify the resulting tables and preserve the ordinary graph checks.
