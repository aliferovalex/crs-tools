## Design

Keep the current settings XML and projection. Verify a changed appearance
parameter list using the native SettingsParameterValue shape and the
confirmed name, expanded type and value. Compare unchanged parameters with
source witnesses. Keep the existing guard on metadata style references.

Designer 8.5.1.1529 preserves Boolean flags, cell marks, direct RGB and
built-in colors, and verified system or style fonts in the same XML form
inside native settings. These shapes require no metadata UUID translation.
Use the common complete settings renderer and whole-file round trip.

The color catalog records the canonical Designer spellings on 8.5.1.1529.
Qualified values resolve by namespace URI before lookup.
