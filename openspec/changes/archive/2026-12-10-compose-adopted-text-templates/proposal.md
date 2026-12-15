## Why

The compiler rejects an unrelated CFE edit when retained adopted text templates are present. The isolated template builder handles their complete resources, but its result currently cannot be combined with edits to other records.

## What Changes

- Compile other edits with the existing property-state projection of retained adopted text templates.
- Preserve the selected template declarations and streams during compilation, and restore their verified native records before final export.
- Compose verified text override additions, changes and removals with other CFE edits in one package.
