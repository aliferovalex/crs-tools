## Why

A managed button and a panel can invoke commands stored inside an existing object. A local CF control confirmed that the layout stores their distinct feature UUIDs while the dependency graph names the single owner. Both addressed and partial preparation currently require the owner's XML even when its native command collection is readable.

## What Changes

- Extend verified form selectors to embedded commands on stationary registered owners.
- Keep the submitted readable layout and verify the feature and owner separately on both sides.
- Share the native command reader and panel and button checks with existing CF and CFE handling.

## Impact

Local CF preparation only. No changes to storage, command serialization or the complete CFE compiler contract.
