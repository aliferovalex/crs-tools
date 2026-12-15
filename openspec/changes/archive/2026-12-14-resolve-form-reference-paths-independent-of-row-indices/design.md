## Hypothesis

A row index selects a row, not a reference target. A managed form bound to a document should use the same proven catalog link as the equivalent document form. A full-input control showed the same reference UUID and terminal code with and without the native row marker. The previous restriction filtered foreign main chains before the resolver saw them. A raw reference with no dereference must not create that extra link.

## Decisions

Use the existing XML and native resolver in both directions. Discover only targets whose generated reference type and terminal binding can be confirmed. Keep the special rules for local columns and aggregates. Confirm the final chain for named crossings. Keep source and target dependencies separate, preserving opaque links outside this proof. Self-references are resolved only when attested by native fields, without inventing target owners or broadening supported metadata classes.

## Verification

Compare unindexed and indexed paths and a direct reference against an owner form control. Assert real native chains and exact relation strengths, including dropping the last crossing. Compare partial and addressed self-reference content with full-input controls. Refuse mismatched chains and unverified traversals. No live server assertions.

## Observed boundaries

The local 0.9.0 controls accepted a document's Ref.Number, Ref.Date and Ref.Rows[0].Text. The control for Ref.Ref.Number failed reverse XML comparison even with declarations available. A separately hidden catalog declaration with a readable document still blocks bootstrap resolution of its CatalogRef field. That case needs proof of the second owner's identity and is outside the self-reference shortcut.
