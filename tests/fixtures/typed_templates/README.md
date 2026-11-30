# Typed template fixtures

`schema.xml` is a synthetic schema with one constant query and one settings
variant. Its namespace/indentation shell was produced by the stock ibcmd-rs
0.4.1 DCS round-trip diagnostic (`IBCMD_RS_DCS_GATE_DUMP_DIR`), from XML generated
by this test. It contains no application data or copied configuration.

The backend's base-free DCS gate compares exported XML lexically, including
namespace declarations and indentation. Tests use its own accepted spelling;
CRS does not rewrite arbitrary submitted XML to pass this gate.

`spreadsheet.xml` is another synthetic stock-exported fixture: one cell,
three columns and a default width. The initial minimal XML omitted `vgRows`;
the stock writer/exporter represents that default explicitly as zero. This
fixture retains the complete exported document, without comparison waivers.

`appearance_xml()` in the test module generates a synthetic grouping-header
appearance. Its parameter names and area structure follow an existing local
platform export; no application template is copied. The model is the
[documented parameter-value based appearance template](https://edt.1c.ru/dev/edt/2025.2/apidocs/com/_1c/g5/v8/dt/dcs/model/appearancetemplate/DataCompositionAppearanceTemplate.html).
English translations of the built-in parameter names do not address the same
platform appearance slots; native load/dump tests detected that distinction.
