## Why

ibcmd-rs 0.9.0 rejects a complete extension XML tree containing an existing
adopted XDTO package, even when the edited object is elsewhere in the tree.
The verified native CFE route already accepts replacement of an existing
schema stream.

## What Changes

- Reuse the retained-property projection during XML compilation when the
  compiler rejects the unchanged XDTO declaration.
- Keep the original adopted declaration and its native body. Allow
  replacement of an existing schema stream only when the compiler output
  reproduces its complete target bytes.
