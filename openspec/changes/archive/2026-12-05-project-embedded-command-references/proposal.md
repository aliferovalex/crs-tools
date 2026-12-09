## Why

A caller can rename an embedded command and edit role rights or a command interface in one preparation. If the companion files still use the former readable command path, the compiler fails despite the command retaining its native identity.

## What Changes

- Resolve retained inline command references in role rights and command interface XML through one native command identity check.
- Preserve independent rights and interface edits and use existing whole-file compilation.
- Support complete, stored partial and addressed preparation in Python.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python reference projection and native inline command profiles.
