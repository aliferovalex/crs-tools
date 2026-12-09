## Why

During partial workspace preparation, ibcmd-rs can rebuild the Configuration body when only a stored child's name changes in Configuration.xml. The captured lab rename keeps the same document UUID and root registration but the rebuilt root drops a native field that is not represented in XML.

## What Changes

Preserve the original Configuration body and native version when the requested root XML change only renames registered existing children whose native memberships and order are unchanged.

## Capabilities

- Modify `partial-xml-change-planning`.
