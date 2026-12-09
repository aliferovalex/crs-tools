## Why

In a complete main configuration export, ibcmd-rs 0.9.0 rejects changing
the UUID of a used characteristic types value while the account XML still
uses the original name. Support for the same operation in CFE established
the required `.7` and `.9` representation.

## What Changes

- Discover retained account streams through the common predefined value proof.
- Compile the provider and affected accounts together in the existing scoped
  resource route, then retain only the verified changes in the complete CF.
