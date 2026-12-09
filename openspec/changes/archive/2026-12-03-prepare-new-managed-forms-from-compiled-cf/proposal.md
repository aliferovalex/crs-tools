## Why

The partial workspace can use a compiled CF for an existing managed form.
Creating a form still depends on the ibcmd-rs layout writer even when the
requested layout is already available in a compiled native configuration.

## What Changes

- Accept the compiled managed stream for a new form whose complete declaration
  and layout are submitted together with its parent registration.
- Reuse ordinary lifecycle compilation for the declaration, registrations and
  other records. Verify the donor stream and bind the final dependency graph.
