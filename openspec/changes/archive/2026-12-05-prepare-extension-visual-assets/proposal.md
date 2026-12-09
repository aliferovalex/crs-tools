## Why

Common pictures and style items are dependencies of forms and templates. ibcmd-rs can compile both from XML, but its CFE load path may keep the old payload or color value when editing an existing object.

## What Changes

- Prepare creation and removal of own common pictures and style items through the common CFE lifecycle.
- Prepare existing common picture content and literal style color edits using verified compiler records and preserve dependent identities.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
