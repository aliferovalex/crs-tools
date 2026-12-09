## Decision

Use the stock compiler for the full predefined file, including the value
identities and all row attributes. When a Base or Leading cell has one
column, resolve its submitted qualified names in the compilation context and
compare their ordered value UUIDs with the generated rows. Add the plan
UUID column using the compiler's existing typed identity and position
structure. Retain the saved cell when its full ordered pairs match.

Always run the existing native validation and whole-file inverse export.
Qualified plan names disambiguate equal value UUIDs in different plans.
