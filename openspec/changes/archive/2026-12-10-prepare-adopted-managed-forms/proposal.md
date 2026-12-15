## Why

ibcmd-rs can compile an edit to a managed form with a BaseForm, but CRS rejects a reference edit because the declaration is borrowed. The same native form envelope is also absent from the creation and registration checks.

## What Changes

- Verify the adopted declaration, stored owner and inherited layout separately from the form's local types and links.
- Reconcile local changes using the existing form stream and metadata graph.
- Extend registration to the confirmed native form shapes and check retained references on removal.
