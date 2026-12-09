## Verified behavior

The captured 8.5.1.1529 chart contains Boolean, number, string, date and reference flags in both AccountingFlag and ExtDimensionAccountingFlag. On the captured native CF and the stock bootstrap result, ibcmd-rs 0.7.0 reported the chart declaration as opaque. The installed exporter path accepts only Boolean flags in these two groups. Bootstrap produced all ten flags with their typed native patterns; the differences from the captured flag records were the compiler's ordinary normalization of unspecified fill values.

On a disposable CF, the stock exporter rendered the same typed attribute bodies as ordinary chart attributes. It retained the simulated attributes' UUIDs and their type XML. Restoring the original collection tags, names and order and removing the two properties belonging only to the temporary attributes reproduced the entire original Configurator declaration.

## Implementation

Recognize the opaque chart rows, verify the owner and the measured group shapes against the native layout, and move only the verified flag rows into the ordinary attribute group of a disposable file-backed CF. Make temporary names unique across groups. Use the same UUIDs and the original shared property bodies. Reuse the stock schema for all application properties and types.

Read only the chart declaration from the projected export. Bind every moved flag back to its original UUID, scope, name and native order before publishing the XML under the original report. Match its owner and path, retain the original form and resource exports, and bind an indexed result to the original CF and its versions. The temporary attribute representation never enters a packet.

The four native snapshots cover both scopes, matching names across scopes, rename, removal and disabled subkonto. Each recovered declaration matches the captured Configurator XML. The export index remains bound to the source CF, and the original form files are identical. The addressed and partial preparation test replaces flags referenced by an unchanged accounting register while retaining typed neighboring flags. Designer 8.5.1.1529 loaded the CF images from the whole-XML creation and rename packets and exported matching chart and managed form files.
