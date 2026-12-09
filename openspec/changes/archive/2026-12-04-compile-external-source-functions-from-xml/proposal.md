## Why

The stock compiler reads existing external source functions but needs a CF
donor when an inline function changes. Its attribute codec emits the same
typed declaration payload as a function in the captured native profiles.

## What Changes

- Compile whole function declarations using a temporary typed attribute.
- Install verified function rows into the compiled source body and verify the
  submitted declaration by inverse export.
- Connect addressed, complete, and partial preparation without a CF donor.
