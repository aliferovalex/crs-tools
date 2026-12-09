## Why

Canonical XML with a journal column or a sequence dimension compiles and round-trips on a local CFE. Journal column edits still stop at the packet graph gate, and sequence root lifecycle preparation lacks a verified route. Both use related native collection and reference-list layouts.

## What Changes

- Share native inline collection verification for journal columns and sequence dimensions.
- Preserve nested UUIDs, validate document and field links, and reconcile the repository features and graph.
- Prepare creation and removal of own sequences from the verified CFE declarations.
