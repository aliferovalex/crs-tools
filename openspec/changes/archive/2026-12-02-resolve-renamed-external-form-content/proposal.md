## Why

The partial planner resolves native external Subsystem Content references against source names. It cannot yet bind a submitted reference to the new name of an external managed form renamed in the same package.

## What Changes

Bind source references and final references independently. Resolve the submitted external form name through the approved relocation and verify the same UUID in the source registration, target registration and subsystem content.
