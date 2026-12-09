## Context

Five KA declarations omitted by the released compiler become exportable after projecting only the terminal LinkItem value in their existing type links. Designer confirms the exact original LinkItem in XML for nested attributes in both classes.

## Decisions

- Reuse the temporary CF projection and proven attribute paths by UUID. Change the terminal value only in the projection and rely on ibcmd-rs to resolve the unchanged data path.
- Require the projected output to have exactly one type link with its data path and projected item. Restore the original item and retain the original native version and record.
- Pass whole declarations to the existing compiler for preparation and verify the resulting XML with the same reader.
