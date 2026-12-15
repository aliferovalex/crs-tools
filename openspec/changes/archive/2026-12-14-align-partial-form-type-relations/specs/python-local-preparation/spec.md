## ADDED Requirements

### Requirement: Partial managed form type ownership
Partial preparation SHALL treat a verified generated form type as a strong reference to its stored owner, applying the existing platform group profile separately. A verified strong use SHALL take precedence over a weak selector for the same owner.

#### Scenario: An attribute and commands share a target
- **WHEN** a managed form references a catalog through both a generated attribute type and standard commands
- **THEN** the packet and verification data SHALL carry one strong catalog relation, matching addressed preparation

#### Scenario: A form loses its last strong use
- **WHEN** the verified source form had a strong type dependency and only a weak command reference remains
- **THEN** the relation SHALL become weak and disappear when its last proven reference is removed
- **AND** unrelated relations and the parent SHALL be preserved
