## Why

A valid CFE can add or remove a local form while changing an adopted owner's
reference assignment. CRS verifies both changes independently but rejects their
combination when the assignment targets an object outside the owner.

## What Changes

- Use the verified assignment projection when assembling the body with the
  target child registration, preserving the original adoption and other data.
- Verify creation with assignment activation and removal with restoration of
  inheritance in one packet each.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: combine verified assignment edits and child registrations.

## Impact

Local CFE preparation and graph verification. The repository protocol and
approval workflow stay the same.
