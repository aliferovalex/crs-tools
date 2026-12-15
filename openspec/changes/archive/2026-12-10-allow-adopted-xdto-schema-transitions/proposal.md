## Why

Designer accepts both a local controlled schema and an inherited schema for
the same adopted XDTO declaration. During the transition, the declaration XML
stays the same, but the native body changes together with the schema stream.
CRS restores the original body and leaves the stream inconsistent.

## What Changes

- Verify the schema bytes and the corresponding native property state together.
- Preserve the verified body and stream transition when preparing a native donor.
- Keep the object UUID, its adoption binding, namespace and service relations.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: add or remove a local schema on a retained adopted XDTO package.

## Impact

CFE native donor preparation and validation of the exported binary resource.
