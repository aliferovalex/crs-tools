## Why

Restoring an existing object's historical files currently rejects changes in
stored membership. Recreating a deleted object alone cannot atomically remove a
later replacement and restore the old owner's registrations and child content.

## What Changes

- Add explicit `restore_children` to object and group restoration.
- Restore historical stored descendants and their owners together, including
  recreation, removal, order and whole files of surviving objects.
- Use the existing addressed graph and independent scope and collection checks.
