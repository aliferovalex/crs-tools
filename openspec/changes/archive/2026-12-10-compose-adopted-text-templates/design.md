## Approach

Reuse the adopted-template projection already used for CFE export. In a temporary compiler source, remove the known template state and keep the original UUID, path, owner registration and available resource files. The compiler must preserve that projected template body and its existing streams exactly. A changed projected record disproves safe composition.

Compile the remaining complete XML through the existing CFE route. Restore the original packed template bodies and streams, applying only the changes from the isolated template builder and its verified state transition. A full reverse export of the assembled CFE must match the submitted tree. The ordinary package preparation verifies the original repository binding, affected UUIDs and stream versions after restoration.
