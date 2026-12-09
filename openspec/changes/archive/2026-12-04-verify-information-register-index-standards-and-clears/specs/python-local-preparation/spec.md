## ADDED Requirements

### Requirement: Prepare a cleared information register index resource from CF

When an explicitly empty whole index XML and a matching resource_cf containing
an empty native .3 stream are supplied, addressed preparation and complete
and partial workspace preparation SHALL preserve the verified empty native
stream.

#### Scenario: Clear a previously populated index collection

- **WHEN** the donor has the same registered owner and its .3 record is an empty collection
- **THEN** the packet replaces only the selected index stream and any separately requested changes
