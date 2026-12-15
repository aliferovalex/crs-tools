## Why

First adoption of an integration service with both adopted and own channels currently requires a prepared CFE. ibcmd-rs 0.9.0 rejects the inherited channel declaration because its readable export has no MessageDirection.

## What Changes

- Allow first adoption with complete extension XML and the registered provider in the main CF.
- Reuse the first-adoption projection and the verified inline collection layout to compile the entire declaration and register the service and its adopted channels.
- Verify that the result matches the complete target export and its repository graph.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Support first adoption of a mixed integration service from complete XML and main CF.

## Impact

Local CFE preparation and planning. Existing CFE input and own-channel editing remain available.
