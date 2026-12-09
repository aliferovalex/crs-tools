## Decisions

Recognize the operating-system error number in ibcmd-rs export diagnostics.
Inspect both the summary and individual failed entries before supplementing
the export or accepting an existing report. Keep allowing verified compiler
coverage gaps in explicitly partial mode. The Python CLI uses its existing
`insufficient_disk_space` response for local write failures.

Write the returned report into the unpublished snapshot before hashing its
files. Preserve a rejected compiler report when space allows. The baseline
pointer is still changed only after coverage and workspace validation.
