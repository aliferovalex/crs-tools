## Design

The form property parser and native slot editor remain shared with CF. Bind form XML to the declaration UUID and the native `.0` record. Record explicit target values and measure source values so clearing a retained value restores its native default. Present the existing compiler pipeline with the remaining XML changes and restore the properties in the compiled record. Update CFE checksums through the existing packed-record replacement. Reverse export supplements only verified properties and compares the full result with the original requested tree.

Hypothesis: the CFE wrapper changes how the record is located and checksummed. The form property slots have the same invariants as CF. A CFE record with a different property layout, an unbound control, changed unrequested streams, or unequal full XML after reverse export disproves this transfer for that image.
