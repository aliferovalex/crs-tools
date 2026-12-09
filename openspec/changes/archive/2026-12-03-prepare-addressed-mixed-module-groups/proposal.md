## Why

The addressed BSL-only route accepts embedded form modules. A change to a form
and to an independently stored module still requires bringing XML declarations
into the input to prepare a single packet.

## What Changes

- Accept groups of existing embedded form modules and standalone editable
  modules with verified canonical XML export paths.
- Verify each module representation using its existing native proof and
  preserve other streams and exact source descriptors.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of whole BSL files.
