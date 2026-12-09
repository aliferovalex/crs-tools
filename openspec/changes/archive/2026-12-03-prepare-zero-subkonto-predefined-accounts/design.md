## Verified behavior

On the captured Designer 8.5.1.1529 snapshots, both linked and unlinked charts with MaxExtDimensionCount equal to zero store Undefined in column 6 of every predefined account row. The same rowset with subkonto enabled carries an empty value table. ibcmd-rs 0.7.0 omits the zero-subkonto stream even when the owner is linked to a chart of characteristic types. Temporarily placing an empty table in those cells allowed stock export with the linked owner and count zero. The exporter wrote empty ExtDimensionTypes elements and omitted empty AccountingFlags, while the platform's source uses the reverse representation.

Stock bootstrap of the genuine no-subkonto XML produces the values of the requested accounts but writes empty tables into column 6. Only a verified empty table may be translated back to the Undefined value measured in Designer.

## Approach

Reuse native predefined rowset validation for UUIDs, names, column mapping and nested items. Adapt column 6 only on a chart verified to have a zero subkonto limit. Refuse nonempty subkonto data. Supply a temporary characteristic types owner for the stock exporter so addressed reads do not depend on unrelated repository objects. Use only the exported chart's predefined file and validate its account identities. Temporary owner and value-table changes never enter a repository packet.

Preserve the complete XML and account schema checks. Confirm a local edit against the native source, the prepared packet and a separate Designer reverse export. Include linked and unlinked source cases and an enabled chart control.

## Verification

With ibcmd-rs 0.7.0, indexed export recovered the complete resource from the linked and unlinked 8.5.1.1529 captures and verified it against Designer XML. The source CF and other application files kept their original hashes. The enabled chart's exported application files matched those produced without the recovery step. The regression test compiled a chart with one account, then built both complete and addressed packets for changing the description and removing the last account. Both resource-only packets retained their chart body. Designer loaded and exported the three verified CF states in a standalone file database.
