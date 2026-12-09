## Why

Sparse preparation already refreshes untouched role exports after an inline rename. Editing the whole Rights.xml in the same submission can still fail when existing selectors retain their former names.

## What Changes

- Reuse stable-UUID role selector projection for edited role files in partial preparation.
- Verify the original and effective XML independently before assembling a packet.
- Refresh the projected working file after confirmation when the original submission still matches.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
