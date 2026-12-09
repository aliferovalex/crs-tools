## Why

Editing a form from a partial XML basis can reach two bootstrap inputs that keep a prefix on the root of `Form.xml`. ibcmd-rs 0.7.0 can choose a different native layout, and verification then rejects the resulting form.

## What Changes

- Normalize only changed submitted form layouts in the ordinary partial bootstrap.
- Use the same verified staging for both the source reproduction and the target of an opaque form rebuild.
- Verify that the returned packet preserves the declaration, unrelated records and an unchanged sparse form module.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
