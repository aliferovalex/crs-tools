## ADDED Requirements

### Requirement: Stable inputs across CFE resource compilation
Local CFE preparation SHALL keep the verified source image, initial XML fingerprint and optional repository archive binding while using a generated resource donor. It SHALL preserve the projection context of the operation and validate the final native records against the original inputs.

#### Scenario: An intermediate compiler produces a resource donor
- **WHEN** preparing a first or retained template, inherited declaration or projected property yields a temporary CFE
- **THEN** the same source and archive are bound once and checked for changes through the final proof
- **AND** a separate projected source or working tree is verified as an independent compilation

#### Scenario: Inputs drift during compilation
- **WHEN** the original CFE, target XML or repository archive changes during resource preparation
- **THEN** preparation fails without publishing the output
- **AND** matching file size and timestamp cannot hide a change to the original CFE bytes
