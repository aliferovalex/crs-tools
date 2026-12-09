## Decision

Extend the information register selector map with the codes confirmed by
platform readback. Keep the existing parse and owner verification and the
independent rule that rejects nonportable LineNumber output for other classes.

Treat an explicitly empty index XML as a whole resource edit when a matching
resource_cf contains an empty native .3 stream. Have the existing inverse
render that stream as an empty collection for comparison. The packet retains
the verified empty stream even when Configurator omits the corresponding XML
file from its export.
