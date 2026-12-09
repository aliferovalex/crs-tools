## Why

Replacing a predefined value at the same name within a retained CFE
characteristic types chart can leave an unchanged account `Predefined.xml`
bound to the old value UUID. ibcmd-rs 0.9.0 rejects the resulting export of
the account stream. Explicitly clearing or renaming the subkonto in XML
already compiles through the existing resource path.

## What Changes

- Select dependent account streams when their names stay the same but the
  provider assigns those names to new predefined UUIDs.
- Compile the selected streams together with the provider and check that
  no account keeps a retired value.
