## Evidence

A genuine 8.5.1.1529 export with MaxExtDimensionCount equal to one printed an empty AccountingFlags element and omitted ExtDimensionTypes. Stock ibcmd-rs 0.7.0 prints an empty ExtDimensionTypes element and omits AccountingFlags with that declaration. Complete preparation using the Designer input failed in the stock load and in CRS base-free verification on the account file.

## Approach

Apply equivalence in the shared XML comparator only within the known predefined accounts envelope. Treat single empty, unadorned collection elements as omissions. Keep duplicates, mixed content, explicit XML whitespace rules, and populated elements strict. The compiler inputs and original XML files remain unedited by this comparison. The stock compiler and the existing verified base-free fallback both use the same end-to-end CRS verification of the full target file.

A filled account compiles in the complete configuration. An addressed read of its existing stream fails because the context includes the characteristic types declaration but omits its predefined resource. Load the provider's version-bound resource from the exact UUID in the native chart. For target compilation, recognize named subkonto references in the predefined account XML and reuse the named-value dependency closure. Keep the provider outside the prepared change when its source is unchanged.

The Designer reverse export of a populated subkonto also includes an empty AccountingFlags element inside that specific row. Stock ibcmd-rs omits it. Apply the same empty collection rule inside the confirmed direct subkonto row path.

## Verification

The regression starts with Designer's empty collection spelling and creates an account under an enabled chart. It assigns a predefined subkonto, then switches turnover from true to false. Complete and addressed preparation keep the chart body and record identities and emit only the account stream for the two edits. Designer 8.5.1.1529 loads and re-exports all three CF states and the full expected account file compares equal. The provider does not change. Negative comparison tests retain populated references, values, duplicates, unknown attributes and explicitly preserved whitespace.
