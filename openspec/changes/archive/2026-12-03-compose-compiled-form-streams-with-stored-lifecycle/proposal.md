## Why

The partial baseline accepts a verified form stream from a local compiled CF
when editing existing objects. A stored-object creation or removal currently
rejects the same form edit, preventing one coherent repository package.

## What Changes

- Accept a compiled form stream for an existing managed form in a stored
  lifecycle package, including a package that creates and removes objects.
- Keep the lifecycle compiler responsible for target registrations and all
  other records. Import only the verified selected form streams.
- Verify the final files, the current snapshots and the combined dependency
  graph before binding a package.
