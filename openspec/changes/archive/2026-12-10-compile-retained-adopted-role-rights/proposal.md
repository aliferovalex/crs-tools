## Why

The compiler emits the visible rights from an edited adopted role, but writes the ordinary role envelope and omits inherited state rows. The complete CFE preparation path currently rejects that stream even for an edit of one existing right with stable selectors.

## What Changes

- Reuse the compiler output for the explicit rights already defined in a verified adopted role.
- Retain the source envelope, native object selectors, omitted inherited rights and hidden denials.
- Verify the assembled stream by full reverse export and normal package checks, including when unrelated CFE objects change.
