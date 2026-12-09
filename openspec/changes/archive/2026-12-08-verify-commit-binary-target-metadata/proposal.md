## Why

The strict commit inspection compares the review with the target description and checks the packed stream versions. A binary object header can still disagree with its reviewed position, version, relation or feature values and pass local inspection.

## What Changes

- Compare the target description with the actual binary object header before the first repository read.
- Reuse the readback metadata checks for stable fields, including relations and features.

## Capabilities

### Modified Capabilities

- `python-commit-inspection`: Bind approved target descriptors and stable metadata evidence to the exact binary payload.
