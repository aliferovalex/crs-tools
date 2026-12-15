## Why
A generated type ID alone cannot compile direct form field bindings when the referenced XML cannot be exported. A local control with the real registered owner and generated pairs in disposable compiler context produced identical bytes for both catalog and document fields.

## What Changes
- Share the temporary declaration builder with native field context.
- Check standard field availability on the source body and verify native chains independently for source and target.
- Keep compiler-only declarations out of writes and real metadata inventories.

## Impact
Addressed and partial CF preparation for managed layouts. No change to full CFE preparation, wire format or server state.
