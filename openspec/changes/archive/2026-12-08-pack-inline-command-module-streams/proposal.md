## Why

On 8.3.27 a built-in command module is a standalone stream, but its storage key uses the command UUID and the packet record uses the owner UUID. The shared revision 6 packer currently recognizes the owner's own slots and the Configuration General feature. A command stream can therefore be emitted with a different version for the same compiled bytes.

## What Changes

- Extend the shared compression profile to streams identified by the native inline command collection of their owner.
- Preserve the current path for an unrelated feature and retain the versions of unchanged command and owner streams.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Use the verified compression for inline command module streams.
