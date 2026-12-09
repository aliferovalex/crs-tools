## Why

ibcmd-rs 0.9.0 rejects a revision 59 form when its trailer includes implicit command panels. Designer accepts these forms in both the no-panel and panel-bearing layouts.

## What Changes

- Share a projection for verified empty implicit panels across CF and CFE decoding.
- Compile CFE changes through that projection and restore the exact native panel records before checking the final XML and building the package.
