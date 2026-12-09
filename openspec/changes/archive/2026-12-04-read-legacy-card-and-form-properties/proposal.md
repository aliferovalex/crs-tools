## Why

The stock compiler omits witnessed card-button and picture-field settings, cannot name one palette colour and prints a form event as a UUID. It also rejects a conditional appearance predicate that has an intact native binding.

## What Changes

- Restore verified card properties, a palette colour, picture drag and the form scale variant using the existing form projection and property editor.
- Resolve a witnessed root event only against its matching native handler.
- Preserve conditional appearance comparisons to a typed boolean through the existing verified binding path.
- Verify whole demo form XML, stream indices and preparation with existing package routes.
