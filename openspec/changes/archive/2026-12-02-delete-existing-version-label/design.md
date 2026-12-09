## Decisions

- The platform 8.5.1.1529 DevDepot request writer registers `removeVersionLabel` with the integer `verNum` parameter. Use the existing authenticated repository session and version history read-back.
- Require the exact name of the one current label. Reuse the existing approval hash, including the complete before state. A delete plan has `after=null`.
- Check the exact approved plan again before sending one request. Accept a successful result only when the same repository version exists with unchanged metadata and no label.
- Verify live read-only preview behavior on the local lab profile. Verify wire parameters, read-back and uncertainty with a controlled repository transport fixture.
