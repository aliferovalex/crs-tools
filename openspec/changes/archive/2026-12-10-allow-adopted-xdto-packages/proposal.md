## Why

Designer accepts an adopted XDTO package used by an extension web service.
ibcmd-rs 0.9.0 fails to export the adopted declaration because it does not
recognize the namespace and package property markers.

## What Changes

- Recover the controlled namespace during verification of a native donor.
- Allow the common XDTO adoption and removal path with an inherited schema or
  a native schema stream supplied by the target.
- Verify the web service's dependency on the adopted package.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: verified adopted XDTO packages in CFE.

## Impact

Local verification of native CFE targets and preparation of the packet graph.
