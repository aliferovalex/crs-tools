## Why

The audit of related repositories found substantial overlap in revision 5 version tokens. Those tokens are identifiers. A controlled comparison is needed before they can guide an experimental incremental baseline for a known clone family.

## What Changes

- Compare equal-token object bodies and streams against independently addressed target reads.
- Assemble a local target image from a checked source generation and the target's addressed delta.
- Record the evidence, exclusions and completeness of the experimental result.

## Capabilities

### Modified Capabilities

- `shared-repository-baseline-audit`: Add controlled revision 5 byte comparisons and an experimental target overlay.

## Impact

The experiment uses read-only repository operations. Source and target cache generations remain distinct. A sample does not promote its candidate image to a verified preparation baseline.
