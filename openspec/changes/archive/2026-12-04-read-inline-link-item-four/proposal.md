## Why

The ibcmd-rs 0.7.0 exporter rejects Catalog and Document attributes whose type link stores `LinkItem=4`. Its compiler and Designer 8.3.27.2342 both retain that value.

## What Changes

Recover the verified type links in full declarations and verify preservation through whole-owner preparation.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Indexed and addressed XML export and preparation of Catalog and Document declarations.
