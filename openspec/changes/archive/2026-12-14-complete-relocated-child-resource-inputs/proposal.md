## Why

Sparse preparation already carries an untouched stored child when its parent is renamed. The neighboring case of a supplied child resource currently fails at registration even if the original declaration, child identity and unchanged parent membership are known. A control test demonstrates this rejection for a managed form layout.

## What Changes

- Reuse the frozen declaration for a registered child with resource input at the new owner path after verifying its original identity.
- Complete missing managed form counterparts from their original verified paths, keeping submitted files authoritative.
- Reject ambiguous registrations, competing paths and unbound files.

## Impact

Local sparse CF preparation, replay and tests. No changes to the protocol, CFE lifecycle or compiler version.
