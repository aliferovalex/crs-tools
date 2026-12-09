## Why

On 8.5.1.1529 the configuration repository updates a retained managed form's stored path after a document rename that keeps its UUID. A native Configurator request sent only the document, and readback confirmed the new form path, old body, old stream version and absence of a form entry in version history. CRS currently sends a redundant form record.

## What Changes

For this platform and scenario, omit unchanged managed-form records whose only verified metadata change is the stored path derived from the renamed document. Continue sending forms with real changes and retain graph membership for all forms.
