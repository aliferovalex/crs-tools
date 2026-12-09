## Why

Historical subtree restoration currently starts below the configuration root.
This rules out a single verified packet that restores root properties together
with historical top-level membership and descendant contents.

## What Changes

- Allow the surviving configuration root as the anchor of an explicit
  `restore_children` request.
- Restore its whole verified declaration and resources alongside the stored
  branches using the existing addressed compiler and graph checks.
- Verify root collection order and exact created and removed UUIDs.
