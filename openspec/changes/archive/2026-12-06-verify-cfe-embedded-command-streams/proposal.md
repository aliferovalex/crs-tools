## Why

Canonical XML and BSL for an embedded catalog command compile and round-trip in CFE. Packet preparation rejects the new command's module stream because it belongs to a verified inline identity rather than a standalone repository object. Existing native command profiles and the CF packet path already identify those streams.

## What Changes

- Use verified native command collection profiles for eligible extension owners.
- Put an embedded command and its module stream under the owning object's repository descriptor.
- Verify creation, edits and removal together with incoming form and command-interface references.
