## ADDED Requirements

### Requirement: Prepare creation of a calculation plan with compiled predefined links

Addressed, bound partial and complete XML preparation SHALL accept a whole Predefined.xml for a new calculation plan and a matching resource_cf. CRS SHALL verify the donor configuration root, the new plan identity and registration, the compiler-generated declaration, the native resource version, and the final linked plan and item identities. Only the selected native stream SHALL be read into the prepared change from the donor.

#### Scenario: A new plan links to existing and newly registered items

- **WHEN** a caller supplies the new plan declaration, root registration, its whole Predefined.xml and the matching resource_cf
- **THEN** the packet contains the new plan and its selected exact resource with Base and Leading links, and verifies the target XML

#### Scenario: The donor has a different declaration or registration

- **WHEN** the donor declaration does not match the compiled new plan or registration is absent from the donor root
- **THEN** preparation rejects the result before publishing a package

#### Scenario: The resource references an unavailable target value

- **WHEN** a supplied resource cannot resolve its links in the final configuration
- **THEN** final export or graph verification rejects the result
