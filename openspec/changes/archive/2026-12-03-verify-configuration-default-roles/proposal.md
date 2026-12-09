## Why

ibcmd-rs compiles a valid Configuration DefaultRoles list and exports it
back correctly. CRS rejects the resulting packet because it mistakes the
native metadata reference wrapper type for a changed application UUID.

## What Changes

- Verify the DefaultRoles property against native slots and the declared XML.
- Exclude only the proven wrapper occurrences from the generic UUID comparison.
- Verify adding, replacing and removing default roles in the normal packet routes.

## Capabilities

- Modify `native-commit-graph` to validate typed default role lists.
