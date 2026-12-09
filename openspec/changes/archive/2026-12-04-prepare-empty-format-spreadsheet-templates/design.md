## Decisions

- Recognize the witnessed MOXCEL native file revisions and the structured empty table in their print and palette trailer. Use a single reversible insertion in a disposable CF and let ibcmd-rs decode the entire spreadsheet.
- Require the projected output to have exactly one recognizable temporary format and no references to it. Remove that format and bind the resulting file to the original stream and version.
- Use the shared template export recovery for full and scoped reads. Compile the actual target XML through stock ibcmd-rs and apply existing whole target verification through the recovery path.
- Designer and ibcmd-rs materialize the same single empty row at index zero when the target has no rows. Compare that placeholder with omission for an unformatted template. Compare sheet dimensions, other rows and all cell content strictly.
- Leave malformed files, other format layouts, and any unrelated export failures to their normal verification rules.

## Verification

Compare the complete XML of the saved 82-row KA document to Designer. Prepare a cell edit in addressed, partial and complete workflows, then prove the changed stream still has the empty native format table. Test refusal of ambiguous layouts and projected format references.
