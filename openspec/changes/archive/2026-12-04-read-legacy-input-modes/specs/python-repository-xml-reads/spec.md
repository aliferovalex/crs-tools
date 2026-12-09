## ADDED Requirements

### Requirement: Read verified legacy input fields with native picture references

CRS SHALL preserve witnessed text input choices, autofill hints, time choices and native picture references in a whole managed form.

#### Scenario: An older form contains input settings omitted by the stock converter

- **WHEN** a whole-form projection proves the identity of an input field and one of its witnessed native input settings
- **THEN** CRS restores that value in the output and rejects a conflicting value or an unverified owner

#### Scenario: A platform picture has a verified numeric reference

- **WHEN** the numeric picture reference has a witnessed spelling and occurs as a typed reference in the original native form
- **THEN** CRS verifies and retains that exact XML reference

#### Scenario: A usual group orders two independent properties differently

- **WHEN** the verified adjacent ShowLeftMargin and Format properties occur in the two witnessed orders
- **THEN** the whole-form comparison accepts equivalent values in either order and detects changes to either property
