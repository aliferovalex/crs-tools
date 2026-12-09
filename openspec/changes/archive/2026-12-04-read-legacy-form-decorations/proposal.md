## Why

The legacy form projection currently stops on decorations that are already readable by the stock converter. This blocks complete XML and package verification for otherwise supported forms.

## What Changes

- Admit witnessed revision 12 label and picture decorations in the managed form projection.
- Verify their identities and associated context menu and tooltip in the whole exported XML.
- Preserve the verified standard command exclusions of revision 70 tables.
- Retain native bindings when a supplied CF normalizes unrelated fields during a plain label title edit.
- Check package preparation and whole-form readback using a native CF.
