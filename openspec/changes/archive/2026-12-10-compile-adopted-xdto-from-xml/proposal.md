## Why

ibcmd-rs compiles adopted XDTO metadata when its controlled fields are
temporarily projected. The same projection already supports ordinary edits
beside a retained package. The complete XML route should also support first
adoption and switching the controlled local schema.

## What Changes

- Reuse the XDTO projection for adding and removing a local schema.
- For first adoption from XML, verify the existing main configuration
  package with the supplied main CF and restore the registration and
  controlled fields in the compiler-generated body.
