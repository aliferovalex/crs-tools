## Why

Preparing a change to the default language requires complete Configuration.xml today. An opaque root can still have independently verifiable native language identity and registrations.

## What Changes

- Expose the source default language in the native root plan and accept a UUID or null as its intended value.
- Prepare the selected or cleared value from an isolated ibcmd-rs compilation, including a newly registered language.
- Verify independently received default language changes during partial baseline advancement.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`: prepare and verify DefaultLanguage with an opaque configuration root.
