## Why

Sparse CF preparation checks a child's UUID and owner during registration discovery. Resource planning currently runs before these declarations exist, so a change of an attachment under a renamed parent requires the child declaration and its unrelated layout. The same change succeeds when submitted in full.

## What Changes

- Build resource routes once the stored registrations have been checked.
- Bind resource edits at relocated child paths to verified declarations and reuse the existing companion recovery rules.
- Keep checks for obsolete paths, missing metadata and unsupported resources.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Use established stored identity to plan nested resource edits.

## Impact

Local sparse CF planning, compilation and review. No protocol changes or repository writes.
