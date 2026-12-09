## 1. Select the affected account streams

- [x] 1.1 Reproduce replacement, rename and removal in a native fixture.
- [x] 1.2 Reuse the complete resource compilation and verify retired references.
- [x] 1.3 Check the packet and the resulting CFE in Designer.

## Results

Local package and plan checks confirmed UUID replacement at the same name,
renaming the value, and clearing the account before deleting the value.
The account UUID, ordering and turnover flag were preserved when the XML
remained equivalent. The unchanged account stream stayed outside the packet
when only an unused provider value changed. A dangling reference was rejected
before package creation. An additional verification checks that a matching
retired UUID in a different provider is outside the affected scope.

Designer 8.5.1.1529 loaded the three prepared CFE files and exported the
expected complete XML trees. A mixed local preparation also combined UUID
replacement with a change of the configuration version.
