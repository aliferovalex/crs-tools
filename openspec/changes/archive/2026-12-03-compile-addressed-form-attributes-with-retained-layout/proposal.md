## Why

ibcmd-rs 0.7.0 can compile form attributes but may ignore them in overlay and reject unchanged standard table bindings in base-free compilation. Valid edits to the attributes of an existing form should still be preparable.

## What Changes

Use the compiler output for the full attribute table and retain the original native visual layout when the complete target XML differs only in its attributes. The usual addressed export and graph checks run on the reconstructed form.
