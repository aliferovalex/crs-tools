## Why

The installed ibcmd-rs compiles a subsystem CommandInterface.xml in a CFE and supports adding, editing and removing its native stream. The extension packet path currently accepts the subsystem declaration and rejects this stream.

## What Changes

- Prepare whole command interface files for own extension subsystems, including a new subsystem and an existing subsystem's stream lifecycle.
- Verify native selectors against their extension owners and reconcile graph links together with Subsystem Content.
- Preserve the source body and other streams when only the interface changes.

## Impact

- Affected spec: partial-xml-change-planning.
- Affected code: extension structured resource binding and packet preparation.
