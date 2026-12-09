## Why

Addressed and partial workspace preparation recognize versioned removals in
`Configuration.Resources.json`. A full XML export currently rejects that
file as an unowned asset. This blocks the same workflow in an ordinary
complete working directory.

## What Changes

- Recognize the removal manifest in full XML preparation, keeping it outside the compiler input.
- Resolve supported root resources and standalone modules through the baseline export and current repository graph.
- Validate stream absence in the whole compiled CF and advance the complete baseline from its receipt.

## Capabilities

- Modify `complete-xml-change-planning` with versioned resource removals.
