## Why

The addressed native root plan can register objects, and a separate route can
prepare root resources. If a resource refers to a new or removed object, these
operations need to be verified against one projected configuration and packed
together.

## What Changes

- Accept supported whole root resources and versioned resource removals
  together with the existing native root registration plan.
- Compile their target references against the planned objects.
- Bind root body changes and changed streams as one root record and packet.
