## Why

ibcmd-rs may reject selected historical resource discovery while a scoped CF
export still contains complete XML. A changed resource cannot use exact
native retention. The addressed current-state implementation already verifies
such export candidates by recompiling them and comparing the native values.

## What Changes

- Reuse the addressed inverse verifier for historical resource export.
- Resolve compiler context only from the respective pinned historical or
  current snapshot, with verified native registrations for a temporary root.
- Submit a whole resource to restoration only when its inverse matches the
  original native values. Retain the existing exact-unchanged fallback when
  an inverse is unavailable.
