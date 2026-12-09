## Why

Addressed preparation already recompiles a proven unchanged declaration when a named inline element is replaced. A replacement of an entire stored declaration at the same qualified path currently leaves its unchanged declaration consumers bound to the removed UUID or TypeId. The final deletion checks then stop a package that the partial or complete preparation path could produce.

## What Changes

- Recognize stored replacement pairs from the already verified lifecycle plan.
- Reuse the addressed declaration selection and native reference proof for stored replacements, their named inline members, and their generated type aliases.
- Confirm the behavior in local packets with both native root collections and the whole root declaration.

## Capabilities

- Modify `python-local-preparation` for addressed declaration recompilation.
