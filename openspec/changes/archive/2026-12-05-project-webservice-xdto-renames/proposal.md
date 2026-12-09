## Why

A web service XML export names its XDTO package by metadata path. A package rename that preserves its UUID should preserve the service's reference and XDTO types, and should allow separate edits to the service.

## What Changes

- Resolve retained WebService.XDTOPackages entries by the native package UUID before compilation.
- Preserve unchanged package data and service streams.
- Use Python for complete, stored partial and addressed XML preparation.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python XML preparation and its regression tests.
