## Why

The stock compiler can change a predefined calculation item while leaving
its input links incomplete. CRS repairs unchanged native cells from the
source, but currently rejects new and changed Base or Leading links.

## What Changes

- Accept a local resource_cf for addressed edits to predefined calculation
  types with links already compiled by the platform.
- Bind the selected native stream to the current calculation plan and
  verify the whole submitted Predefined.xml and references.
