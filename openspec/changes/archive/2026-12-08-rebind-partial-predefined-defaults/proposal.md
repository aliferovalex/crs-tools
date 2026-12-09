## Why

The addressed route can recover a whole typed default declaration from
source snapshots. The partial CF route handles that same declaration when
submitted, but leaves a stale value when only the provider is materialized.

## What Changes

- Discover predefined body references from the pinned CF and frozen coverage.
- Include matched whole declarations with the existing inferred resources.
- Reconstruct the inferred owners when checking the reviewed compilation.
