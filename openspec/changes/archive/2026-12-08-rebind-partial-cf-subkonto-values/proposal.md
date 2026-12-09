## Why

When only the characteristic types chart is materialized in a partial
workspace, replacing a used predefined value UUID produces a `.7`-only
packet. The retained account `.9` still refers to the previous UUID.

## What Changes

- Discover consumers from the version-bound native account streams.
- Compile the provider and affected frozen account files together without
  requiring extra materialization in the working directory.
- Recheck the inferred dependencies and retired values during packet binding.
