## Why

Some Designer forms use revision 70 tables with an explicit visibility tuple, or revision 73 tables whose search decorations already have revision 6. The current projection rejects these records before the stock decoder can read them.

## What Changes

- Accept the measured visibility and search decoration variants while preserving their native values.
- Verify that the compiler retains source properties as well as the table hierarchy.
- Verify XML package preparation and readback in Designer.
