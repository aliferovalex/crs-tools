## Why

ibcmd-rs 0.9.0 rejects a rename of an existing report form with the same UUID. A native experiment shows that changing the verified form name alone updates both its exported path and the owner's default-form XML. The owner's native registration and assignment remain bound to the same UUID.

## What Changes

Use the existing CFE form rename route for verified own forms of supported own extension objects. Bind registration and default-form name changes to the verified owner and preserve native assignments by UUID.
