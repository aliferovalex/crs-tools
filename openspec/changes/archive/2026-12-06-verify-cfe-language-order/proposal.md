## Why

ibcmd-rs 0.7.0 can bootstrap a CFE with reordered existing languages. Loading
the same export against its source CFE fails the root round trip. CRS must
separate the root registration and descriptor positions from language content
when constructing the repository packet.

## What Changes

- Accept a verified permutation of the existing root Language collection.
- Preserve language UUIDs, packed bodies and original and local versions
  for changes limited to position.
- Keep independent language edits on the normal content version path.
