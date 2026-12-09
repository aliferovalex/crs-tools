## Why

A CF accepted by Designer with a nonempty native NamePrefix can lose its Configuration.xml declaration in the stock ibcmd-rs 0.7.0 export. This blocks complete XML workspaces and can make a compiler round trip misleading. The native root plan already writes the property to the verified platform field.

## What Changes

- Verify the configuration prefix against the actual root body during XML export and preparation.
- Preserve the platform property and unrelated root fields when preparing a complete or addressed XML edit.
- Confirm with a native Designer export before treating the compiler path as supported.

## Capabilities

### Modified Capabilities

- `python-repository-xml-reads`
- `complete-xml-change-planning`
