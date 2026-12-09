## Why

Designer stores ordinary groups, pages and several other containers in the same native revision 22 record. Stock ibcmd-rs 0.7.0 can fail to read a complete form containing this record even when it can compile the same Form.xml.

## What Changes

- Read verified group records and their nested controls through the existing temporary managed-form projection.
- Preserve the parent, order, identity and kind of every recovered group and child.
- Verify that the recovered whole form can be edited and prepared for a repository package.
