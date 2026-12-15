## Why

ibcmd-rs 0.9.0 rejects a whole-tree load of an extension that contains the measured adopted external table. A prepared native CFE can supply an edited table. The existing metadata overlay can also compile header values directly from the table declaration.

## What Changes

- Prepare existing adopted external table comment and synonym changes from complete target XML.
- Reuse the header overlay for compilation and the retained property projection for the rest of the extension tree.
- Verify the original binding, original field registrations, entire target XML and the scope of the resulting packet.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Compile the common properties of an existing adopted external table directly from XML.

## Impact

Local CFE preparation and planning. The packet format and the supplied CFE route stay the same.
