## Why

The complete and partial CF routes discover account predefined resources
that still reference a replaced value UUID. Addressed preparation already
has pinned descriptors and can read the same native records, but currently
compiles only the submitted provider when the account XML is absent.

## What Changes

- Share native account discovery with the partial CF route.
- Load verified declarations and predefined resources of affected accounts
  into the existing addressed compilation.
- Recheck the inferred stream bindings before assembling the package.
