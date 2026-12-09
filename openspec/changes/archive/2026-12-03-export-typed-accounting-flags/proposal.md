## Why

Stock ibcmd-rs 0.7.0 compiles accounting flags with non-Boolean types, while its CF exporter omits the entire ChartOfAccounts declaration when either flag collection contains such a type. The omission prevents whole-file verification and therefore placement of valid configurations.

## What Changes

- Recover the ChartOfAccounts declaration through the existing ibcmd attribute exporter when its native accounting flags require that route.
- Validate the original scopes, names, UUIDs and the full exported declaration before using it for preparation.
- Preserve the original native CF and all separately exported resources.

## Capabilities

### Modified Capabilities

- `python-repository-xml-reads`
- `complete-xml-change-planning`
