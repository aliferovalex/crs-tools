## Why

An exchange-plan Content.xml can be available in a partial XML basis even if one of its existing participants has no exported declaration. The compiler currently cannot bind that participant.

## What Changes

- Resolve existing participants from their native names and parent registrations.
- Supply verified temporary declarations to the stock compiler and keep native participant bodies in the source.
- Use the same context when creating a plan with a whole Content.xml.
- Validate compiled hidden participant UUIDs and recording modes in the Content stream.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Compile exchange-plan content with verified native participants.

## Impact

Partial lifecycle discovery, compiler context, packet validation and coverage documentation.
