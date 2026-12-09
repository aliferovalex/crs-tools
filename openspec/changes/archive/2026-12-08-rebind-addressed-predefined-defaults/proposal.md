## Why

Addressed preparation already recompiles a typed default value when both
the provider and the consumer declarations are submitted. If the consumer
is absent from the editable workspace, the final check finds a retired
UUID and refuses a valid same-name replacement.

## What Changes

- Discover unchanged metadata bodies with typed predefined references.
- Read their whole declarations from the same pinned source.
- Reuse ordinary addressed compilation and its final reference checks.
