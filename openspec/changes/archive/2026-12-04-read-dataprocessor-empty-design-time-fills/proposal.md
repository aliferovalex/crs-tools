## Why

ibcmd-rs 0.7.0 rejects a DataProcessor declaration when a tabular attribute with a primitive type stores a DesignTimeRef with zero owner and value UUIDs. The KA witness contains two string attributes with this value. A typed empty reference to an actual enumeration in the same declaration is valid when the enumeration is available.

## What Changes

Recover the XML of those verified tabular attributes while preserving the original native body and its version binding. Verify local preparation of full declarations that retain those values through the normal compiler and packet path.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.
