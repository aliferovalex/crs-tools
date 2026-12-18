import base64
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from crs_tools.changes import root_append


OLD = "99191419-8056-451c-81da-93410acb4324"
NEW = "b28f0d07-3db7-4ffe-9d0a-67c699285f57"
DECLARATION = f"""<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses">
<DataProcessor uuid="{NEW}"><Properties><Name>Sample</Name></Properties></DataProcessor></MetaDataObject>"""
FORM = """<Form xmlns="http://v8.1c.ru/8.3/xcf/logform"
 xmlns:v8="http://v8.1c.ru/8.1/data/core"
 xmlns:cfg="http://v8.1c.ru/8.1/data/enterprise/current-config">
<Attributes><Attribute name="Object" id="1"><Type><v8:Type>{kind}</v8:Type></Type>
</Attribute></Attributes></Form>"""


class RootAppendTests(unittest.TestCase):
    def candidate(self, order, form_type, extra=(), *, kind="DataProcessor", declaration=None, folder=None):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Configuration.Children.json"
            path.write_text(json.dumps({"schema": 1, "collections": {
                kind: {"before": [OLD], "after": order}}}), encoding="utf-8")
            branch = (folder or kind + "s") + "/Sample"
            files = [path.name, branch + ".xml", branch + "/Forms/Main/Ext/Form.xml", *extra]
            form = FORM.format(kind=form_type)
            owner = DECLARATION.replace("DataProcessor", declaration or kind)
            docs = {name: (raw, ET.fromstring(raw), {}) for name, raw in zip(files[1:], (owner, form))}
            return root_append.candidate(path, docs, files)

    def test_self_referencing_form_uses_compact_append(self):
        self.assertEqual(self.candidate([OLD, NEW], "cfg:DataProcessorObject.Sample"), {NEW})

    def test_self_references_follow_collection_and_type_profiles(self):
        for kind, prefix, folder in (("Catalog", "CatalogRef", "Catalogs"),
                                     ("Document", "DocumentObject", "Documents"),
                                     ("Report", "ReportObject", "Reports"),
                                     ("BusinessProcess", "BusinessProcessObject", "BusinessProcesses")):
            with self.subTest(kind=kind):
                self.assertEqual(self.candidate([OLD, NEW], f"cfg:{prefix}.Sample", kind=kind, folder=folder), {NEW})

    def test_owner_identity_and_collection_must_match(self):
        for value in ("cfg:CatalogRef.Sample", "cfg:DocumentRef.Sample2", "cfg:Unknown.Sample"):
            self.assertIsNone(self.candidate([OLD, NEW], value, kind="Document"))
        for option in (dict(declaration="Report"), dict(folder="Reports")):
            self.assertIsNone(self.candidate([OLD, NEW], "cfg:DocumentRef.Sample", kind="Document", **option))
        self.assertIsNone(self.candidate([OLD, NEW], "cfg:DocumentRef.Sample", kind="Unknown"))
        self.assertIsNone(self.candidate([OLD, OLD], "cfg:DocumentRef.Sample", kind="Document"))

    def test_external_reference_position_changes_and_other_edits_use_full_context(self):
        self.assertIsNone(self.candidate([OLD, NEW], "cfg:CatalogRef.Products"))
        self.assertIsNone(self.candidate([NEW, OLD], "cfg:DataProcessorObject.Sample"))
        self.assertIsNone(self.candidate([OLD, NEW], "cfg:DataProcessorObject.Sample", ["Ext/SessionModule.bsl"]))

    def test_partial_or_misregistered_groups_are_not_candidates(self):
        extra = "42672a2a-a553-4aed-94b9-9fb53bc069a6"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Configuration.Children.json"
            owner = "DataProcessors/Sample.xml"
            layout = "DataProcessors/Sample/Forms/Main.xml"
            branch = DECLARATION.replace("</DataProcessor>",
                "<ChildObjects><Form>Main</Form></ChildObjects></DataProcessor>")
            child = DECLARATION.replace(NEW, extra).replace("DataProcessor", "Form").replace("Sample", "Main")
            def choose(xml, **options):
                plan = dict(schema=1, collections={"DataProcessor": dict(before=[OLD], after=[OLD, NEW])})
                path.write_text(json.dumps({**plan, **options}), encoding="utf-8")
                docs = {key: (raw, ET.fromstring(raw), {}) for key, raw in xml.items()}
                return root_append.candidate(path, docs, [path.name, *docs])
            complete = {owner: branch, layout: child}
            self.assertEqual(choose(complete), {NEW, extra})
            self.assertIsNone(choose({owner: branch}))
            self.assertIsNone(choose({owner: DECLARATION, layout: child}))
            self.assertIsNone(choose({owner: branch, layout: child.replace(extra, NEW)}))
            self.assertIsNone(choose({owner: branch, layout: child.replace("Main", "Other")}))
            self.assertEqual(choose(complete, properties={"Comment": dict(before="", after="Edit")}), {NEW, extra})
            self.assertIsNone(choose(complete, properties={"Unknown": dict(before="", after="Edit")}))
            self.assertIsNone(choose(complete, properties={"Version": dict(before="", after=123)}))
            self.assertIsNone(choose(complete, default_language=dict(before=OLD, after=NEW)))
            self.assertIsNone(choose(complete, default_roles=dict(before=[], after=[OLD])))
            self.assertIsNone(choose(complete, collections={
                "DataProcessor": dict(before=[OLD], after=[OLD, NEW]), "Catalog": dict(before=[], after=[NEW])}))

    def test_packed_token_root_requires_full_context_before_rebuilding_descriptors(self):
        from crs_tools.metadata import metadata_identifiers
        from crs_tools.formats import native_metadata as native
        from crs_tools.changes.bootstrap_context import ContextRequired
        from test_repository_cache import snapshot

        token = base64.b64encode(bytes(range(20))).decode()
        a = native.atom
        header = [a(6), a(OLD), a(metadata_identifiers.class_id("Configuration")), a(native.ZERO),
                  a(native.ZERO), a(1), a(1), a(token), a(token), a("Root", True), a(0),
                  [a(0)], [a(0)], [a(0)], [a(0)], a("", True), [a(0)]]
        encoded = snapshot(OLD, [header, [a(0)], [a(0)]], b"{0}")
        with self.assertRaises(ContextRequired):
            root_append.compact_inventory({"snapshots": [encoded]}, OLD)
