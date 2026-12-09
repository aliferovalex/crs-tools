## Why

Stock ibcmd-rs 0.7.0 can compile and export a complete list form from Designer XML while dropping a table when reading the original 8.5.1 native form.

## What Changes

- Read independently measured legacy table layouts and their nested fields through a temporary stock compiler projection.
- Publish complete Form.xml only when the ordered identities of the table and its columns can be recovered.
- Allow whole-file preparation against the recovered layout.
