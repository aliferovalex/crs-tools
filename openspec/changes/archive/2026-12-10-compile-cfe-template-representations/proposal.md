## Why

ibcmd-rs can create extension templates in supported representations but rejects changing the representation of an existing own template when loading against its original CFE. CRS can already verify and package the change with a target CFE. A complete XML export should be sufficient when the existing creation compiler can produce that target.

## What Changes

- Reuse the temporary creation route for own common and nested templates whose identity and registration stay the same while their supported representations change.
- Reuse complete target compilation when the change also modifies the report's main schema assignment.
- Verify the result through the existing whole-export, source binding and template dependency checks. Keep supplied target CFE support.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Compile supported template representation changes from complete extension XML.

## Impact

Local preparation of CFE changes. The repository operation and packet format stay the same.
