## Why

The stock compiler writes a predefined calculation value identity in each
Base and Leading row. Configurator expects both the plan and the value UUID.
CRS can already carry saved links or a verified CF resource. Editing links
from XML requires completing the compiler's rows with verified plan UUIDs.

## What Changes

- Resolve qualified calculation references against the planned metadata and
  compiler-produced predefined items.
- Complete the generated rows in addressed and workspace preparation, then
  verify the assembled configuration against the whole file.
