## Hypothesis

The byte-preserving declaration merge applies to a managed form if each value can be attributed to one unambiguous owner. Unlike a metadata declaration, the owner is identified by its parent, collection, kind, id and name. Selecting an inherited control in BaseForm, losing a staged edit, or accepting a structural change would falsify this assumption.

## Design

Reuse the existing UTF-8 XML parser, element spans, snapshot comparison, staged/worktree replay and all-or-nothing task gate. Select only managed layouts. Walk the active form and uniquely identified owners, including nested groups, columns, attributes and commands. An event is identified by its name and call type. Treat complex property content atomically. Keep inherited BaseForm, owner identity, containment and order outside editable spans. Allow omitted scalar values only where the original XML provides an unambiguous layout. Fail closed on ambiguous or incompatible XML. Do not use a textual merge or serialize the entire tree.

## Verification

Exercise independent and competing edits, stable identity, extension inheritance, repeated apply, index separation and a mixed-file conflict. Replay controlled edits on local KA Test CF and CFE layouts without writing to 1C.
