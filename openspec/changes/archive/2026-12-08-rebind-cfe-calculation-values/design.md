## Design

Reuse the predefined identity mapping from the subkonto work. Calculation
tables store both the plan and item UUID, so discover exact consumers from
these pairs. Unchanged calculation XML joins the existing predefined
compiler input. The existing native table completion fills in the plan
column from the compiled owners. The shared final check compares the
expected translated tables to the compiled streams and rejects references
to retired items. Full reverse export still checks all XML.

The hypothesis fails if an unaffected table or owner changes, a retired
item remains referenced, or the repaired CFE fails independent export.
