## Why

Verified complete XML preparation can preserve unchanged native forms when a change creates objects or removes objects. A single target containing both operations currently falls through to whole-tree compilation and can fail on an unchanged form that ibcmd-rs cannot write.

## What Changes

- Compose verified removals and compiled creations on one intermediate CF.
- Use one complete XML and native graph verification for the final candidate, including the remaining references and retained objects.
- Support replacing a declaration at its existing XML path when a new UUID replaces a removed one and all ownership and dependency checks pass.

## Capabilities

- `complete-xml-change-planning`
