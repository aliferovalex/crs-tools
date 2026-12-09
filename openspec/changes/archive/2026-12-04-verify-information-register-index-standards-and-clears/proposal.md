## Why

The information register index reader currently resolves only Period among
the native standard selectors. Configurator confirms that Recorder,
LineNumber, and Active are valid on a recorder-subordinate register.
It also omits the XML file after clearing while retaining an empty native
index stream.

## What Changes

- Resolve the other three confirmed standard field codes in information
  register indexes.
- Verify clear operations through resource_cf in addressed, complete, and
  partial preparation using Configurator's empty stream.
