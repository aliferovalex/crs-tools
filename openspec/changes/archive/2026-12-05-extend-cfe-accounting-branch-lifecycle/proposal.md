## Why

Existing own accounting and calculation registers and charts can be edited in CFE. The compiler also builds a new branch of linked charts and registers, but local packet preparation rejects creation when the class is absent from the extension lifecycle. A reproduced case was rejected for the new chart of characteristic types before building the packet.

## What Changes

- Add create and remove support for compiler-verified own charts of accounts, charts of characteristic types, accounting registers, and calculation registers.
- Verify root registrations, generated types, field features and dependency updates in the packet.
- Reuse existing protections for retained references when deleting a branch.
