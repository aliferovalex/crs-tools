## Why

The addressed BSL-only route verifies both canonical module paths and native
owners, but requires that each standalone stream already exist. A valid
first object module or a module of an existing inline command still needs
its owner's XML.

## What Changes

- Accept nonempty whole BSL for a verified standalone slot of an existing owner.
- Add the compiler-produced stream to the owner's packet alongside other BSL edits.
- Keep an empty file for a previously absent module as a no-op.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of first standalone BSL.
