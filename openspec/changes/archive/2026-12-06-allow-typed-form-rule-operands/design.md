## Design

Use the existing comparison parser, settings projection and binding records.
For local fields, compare the declared type and native pattern. A changed
comparison signature requires the same confirmed field and owner chain.
Continue to require the original signatures when CRS cannot prove an
independent local declaration.

Designer 8.5.1.1529 confirms explicit text, decimals and local date-time
values. Keep validation by operand type and restrict text or order
comparison to the corresponding type family. Use the existing complete
settings renderer when a string value changes, so XML entities and literal
whitespace survive.

Remove the projected rule's indentation when its element occupies complete
lines. Keeping an empty line at that position can make the stock indexed
CFE load reject an otherwise valid layout edit.
