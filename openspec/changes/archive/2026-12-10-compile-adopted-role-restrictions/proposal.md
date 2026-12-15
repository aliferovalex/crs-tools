## Why

The compiler emits valid visible restriction matrices for an existing adopted role, but the reconstruction step currently rejects any difference in those matrices.

## What Changes

- Reuse the complete compiler-generated restriction matrices for selected explicit rights.
- Preserve the adopted role envelope, right inventory, hidden states and unchanged native restrictions.
- Verify addition, editing and clearing of readable restrictions against Designer outputs.
