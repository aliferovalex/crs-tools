## Why

The stock compiler can silently drop ChildItemsTitleLocation and MarkRequiredComplete from form XML. Their native values have been independently confirmed in Designer 8.5.1.1529.

## What Changes

- Restore the two measured properties from the original form stream during XML export.
- Preserve their requested values when compiling complete, sparse and addressed XML changes.
- Include common commands named by a form command interface in scoped compilation.
- Keep independent XML readback and native identity checks before packet creation.
