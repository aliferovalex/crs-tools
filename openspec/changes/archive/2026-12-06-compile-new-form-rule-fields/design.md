## Design

The existing projection and layout composition remain the boundary for the
compiler. A rule path is deferred only if its target XML declares a verified
local field absent from the source, without reusing a source identity.

After compilation compare the original retained bindings, native settings
and untouched sections as before. Use the composed layout and target XML to
build the new field chain. Compare existing records for any retained
ValueTable binding after excluding only the declared new direct columns.
Previously bound fields, including other kinds of table, retain their
original checks.

The Designer fixture starts with a ValueTable and no rule. Its edited form
adds a Boolean attribute and uses both fields. The stock indexed load fails
on the full form and succeeds on the exported layout without the rule.
