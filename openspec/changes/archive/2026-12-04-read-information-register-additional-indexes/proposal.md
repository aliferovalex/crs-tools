## Why

Configurator 8.5.1 and 8.5.4 load and export InformationRegister additional
indexes from the physical .3 record. ibcmd-rs 0.7.0 reports that record as
opaque. These XML resources should be visible in the local baseline so that
their contents and dependencies can be verified.

## What Changes

- Register the platform-confirmed .3 resource route.
- Recover whole AdditionalIndexes.xml from supported native index records in
  configuration and addressed export, proving the owner and existing version.
- Preserve the exporter’s opaque status for layouts that cannot be read.
- Accept resource_cf for the whole additional index file of an addressed
  information register, using the original CF stream.
