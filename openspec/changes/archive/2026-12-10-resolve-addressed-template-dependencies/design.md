## Approach

Convert existing XML type and resource reference classifications into class-qualified owner paths or exact StyleItem UUIDs. Start from the verified extension root, enumerate the relevant stored collections, and resolve each path by class, owner and exact name. Batch descriptor requests per collection and fetch only matching bodies. Keep the names of all looked-up style declarations so absence of a built-in style name is proved independently of the scoped CFE inventory.

The hypothesis is disproved if the compiler cannot reconstruct the reference from the registered provider, if the packet does not replace the relation with the verified UUID, or if the addressed route needs the complete repository graph for a direct registered dependency.
