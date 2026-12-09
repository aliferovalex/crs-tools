## Why

The versioned resource plan can remove standalone modules in BSL-only groups.
An XML edit in the same submission currently sends that plan to the root
resource route, where non-root module paths are refused.

## What Changes

- Carry verified module removals into the addressed whole-XML lifecycle.
- Carry the same removals when root membership is described by `Configuration.Children.json`.
- Use the pinned owner declaration as context when a removed module's owner
  has no submitted XML.
- Verify that the final packet contains the compiled XML and omits the
  requested streams.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of whole XML with module removals.
