## Decision

Use the existing checked chart layout and predefined-resource recompilation.
Check that the XML and native bodies identify the same own chart. Apply the
requested limit in the temporary base before calling the stock CFE compiler.
Force the resource through ordinary CF compilation when switching between
zero and a positive limit, even when the predefined XML is semantically equal.
The compiled resource supplies the native representation for the target
limit. Other declaration edits are still passed through the stock compiler.

## Falsification

The model is wrong if the target XML, the chart identity, a predefined UUID,
the subkonto cells or the rest of the CFE differs from the native witness.
Verify a cycle between zero and one with a configured characteristic chart,
including the case with an unchanged predefined XML file.
