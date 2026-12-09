## Why

Replacing a managed form under its existing name can update a native role stream without changing `Rights.xml`. The current extension packet stops on the stream's missing XML diff, even when the new CFE exports exactly to the target.

## What Changes

- Permit a changed structured stream when its unchanged XML names a verified replacement and the native payload differs only in the corresponding reference slots.
- Reuse the native slot readers, the named replacement proof used for partial configuration resources and the existing packet graph checks.
- Expose verified stream substitutions in the preparation plan.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Include verified native stream substitutions after CFE replacement.
