import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/Сериализация"))

import root_append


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
    def candidate(self, order, form_type, extra=()):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "Configuration.Children.json"
            path.write_text(json.dumps({"schema": 1, "collections": {
                "DataProcessor": {"before": [OLD], "after": order}}}), encoding="utf-8")
            files = [path.name, "DataProcessors/Sample.xml", "DataProcessors/Sample/Forms/Main/Ext/Form.xml", *extra]
            form = FORM.format(kind=form_type)
            docs = [(raw, ET.fromstring(raw), {}) for raw in (DECLARATION, form)]
            return root_append.candidate(path, docs, files)

    def test_self_referencing_form_uses_compact_append(self):
        self.assertEqual(self.candidate([OLD, NEW], "cfg:DataProcessorObject.Sample"), NEW)

    def test_external_reference_position_changes_and_other_edits_use_full_context(self):
        self.assertIsNone(self.candidate([OLD, NEW], "cfg:CatalogRef.Products"))
        self.assertIsNone(self.candidate([NEW, OLD], "cfg:DataProcessorObject.Sample"))
        self.assertIsNone(self.candidate([OLD, NEW], "cfg:DataProcessorObject.Sample", ["Ext/SessionModule.bsl"]))
