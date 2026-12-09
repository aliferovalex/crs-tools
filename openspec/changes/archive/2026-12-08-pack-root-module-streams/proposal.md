## Why

On 8.3.27 Designer stores standalone configuration modules under the General feature UUID. The shared revision 6 packer recognizes module slots only under the repository object's own UUID. As a result, root modules can acquire a different compressed representation and stream version even when the compiled bytes are the same.

## What Changes

- Resolve the General feature from the native root body and verify its ownership before selecting the existing module compression profile.
- Supply the repository platform to the addressed root resource path.
- Verify the resulting module streams and retained sibling versions using local native CF data.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Use the common standalone module packing profile for configuration root streams.

## Impact

The change applies to the shared revision 6 packer on the measured 8.3.27 family. It uses existing native routes and version calculation, with no change to compiler I/O or the wire format.
