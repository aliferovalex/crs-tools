## Why

The whole-resource route for adopted templates can produce the correct Data Composition Schema stream when the stock compiler has the verified metadata declarations referenced by the schema. The current isolated template input omits those declarations.

## What Changes

- Add retained adopted Data Composition Schema overrides to whole-resource preparation.
- Resolve each source and target schema against the declarations for its own revision.
- Compose a schema edit with provider lifecycle changes and verify the resulting dependency graph.
