## Design

Separate the projected records needed by the compiler to read the old CFE from the records restored into the new CFE. Use the complete declaration inventory to identify removed form UUIDs, including when a new form registers under the same name. Compile the target through the unchanged lifecycle route, verify the old body and stream are gone, and restore projected bytes only to retained forms. A rename retaining the UUID does not count as deletion.
