## ADDED Requirements

### Requirement: Compile addressed layout and removed BSL as one form stream

When the target submits a whole existing managed form layout and omits its previously exported module, addressed preparation SHALL clear that native module using the form's existing stream when needed. It SHALL preserve the layout from the preceding compiler step during module compilation, verify both files and represent the omitted module as a deletion.

#### Scenario: An existing calculation form has a standard column and a removed module

- **WHEN** a whole layout edit omits the verified existing `Module.bsl`
- **THEN** preparation can apply the layout and clear the module in one form stream using the native base
- **AND** preparation records the deletion and verifies the whole compiled layout and empty native module
