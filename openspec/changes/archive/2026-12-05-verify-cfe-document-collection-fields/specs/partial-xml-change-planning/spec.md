## ADDED Requirements

### Requirement: Extension preparation verifies inline rows of document collections

CRS SHALL prepare compiler-verified changes to columns of own document journals and dimensions of own sequences. It SHALL reconcile their features and references with the repository archive after verifying the complete CFE export.

#### Scenario: An inline row has document field links

- **WHEN** the target adds, edits, or removes a journal column or a sequence dimension
- **THEN** the packet preserves the identities of retained rows and reflects the verified document field links

#### Scenario: The target creates or removes an own sequence

- **WHEN** the complete target registers or removes the sequence in the extension root
- **THEN** the packet carries the verified owner and inline features and rejects removal if a retained reference remains
