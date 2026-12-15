## Why

The addressed preparation route can edit a retained managed form without a workspace baseline. The selected-object exporter misses a form whose native layout contains an inherited BaseForm, even though ibcmd-rs can export the same records as a configuration fragment.

## What Changes

- Reuse scoped fragment export for the verified inherited form layout.
- Use the native extension root and owner collections to verify the selected form and limit the fragment to available records.
- Prepare an addressed stream edit with the existing whole-file and inherited layout checks.
