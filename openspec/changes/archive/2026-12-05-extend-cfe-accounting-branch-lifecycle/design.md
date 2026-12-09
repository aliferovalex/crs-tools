## Design

Use the existing stored-object lifecycle after the whole CFE compiles and round-trips. Match the root child collection through the metadata schema, and derive facts and dependencies from the compiled bodies and the whole typed declarations. Use the same feature and link checks as for edits to existing objects. Verify accounting register links to the chart of accounts, chart links to the chart of characteristic types, and calculation register links to the chart of calculation types. Preserve unchanged archived descriptors and streams of participating objects.

On removal, verify the ownership and the final root registration. Resolve dependencies against the target inventory, reject retained references to removed identities, and carry the historical descriptor for deleted objects in the packet. Verify creations and removals separately before composing them with edits to surviving owners.
