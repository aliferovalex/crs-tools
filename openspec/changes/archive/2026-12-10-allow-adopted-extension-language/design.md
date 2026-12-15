## Context

The root collection and position logic already handles retained adopted
languages. First adoption uses the same class and native binding envelope as
other adopted root records. The verified source and target both retain the
default language of the main configuration.

## Decisions

Use the common lifecycle validation for the class and keep the existing
language collection, default assignment, position and dependency checks.
Check both compiled XML and a native target donor against Designer. Verify
that retained languages preserve their content versions and that removal
does not leave an incoming reference.

## Verification

Compare the two packet directions with independently exported CFE images.
Verify the root collection, native language body and binding, unchanged
default assignment and capture scope.
