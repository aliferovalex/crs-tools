## Why

Direct paths on a managed form already resolve standard fields from an unchanged registered owner without a usable XML export. A direct attribute of that same owner binds by UUID. The partial dependency pass still requests an unavailable XML declaration for this UUID even after the compiler produces the same stream as a full input.

## What Changes

- Generalize the existing main-field proof to direct attributes from the registered Attribute collection. Verify their UUIDs against live owner features before packaging.
- Reuse the per-side feature proof for dependencies. Stage only the named attributes in disposable compiler input and preserve ordinary full XML precedence.

## Impact

Local addressed and partial CF preparation only. No repository protocol changes, CFE admission changes or new serialization rules.
