## Why

The partial baseline accepts a compiled donor for a new managed form.
Addressed preparation requires a baseline to use that donor, even though
it can verify a form creation against snapshots and the current graph.

## What Changes

- Accept `form_cf` for newly registered managed forms in addressed preparation.
- Verify the compiled donor and the combined addressed result using the same
  whole-file and native graph checks as the existing lifecycle.
