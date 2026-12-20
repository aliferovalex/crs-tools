"""Check public documentation without credentials or repository calls."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from crs_tools.agent import cli, mcp

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "cli.md"


class ReferenceTests(unittest.TestCase):
    def test_up_to_date(self):
        subprocess.run([sys.executable, "-B", str(ROOT / "tools/build_cli_reference.py"), "--check"],
                       cwd=ROOT, check=True)

    def test_public_actions_and_schemas(self):
        content = REFERENCE.read_text(encoding="utf-8")
        sections = {s.splitlines()[0]: s for s in content.split("\n## ")[1:] if s.splitlines()[0] in cli.ACTIONS}
        self.assertEqual(set(sections), set(cli.ACTIONS))
        public = mcp.tool_definitions()
        for name, tool in mcp.tool_definitions(True, True).items():
            action = mcp.TOOL_ACTIONS[name]
            with self.subTest(action=action):
                section = sections[action]
                self.assertIn(f"`{name}`", section)
                blocks = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", section, re.S)]
                self.assertEqual(blocks.pop(), tool["inputSchema"])
                self.assertEqual(len(blocks), int(name in public))
                if blocks:
                    self.assertEqual(blocks[0]["action"], action)
                    self.check_example(blocks[0])

    def test_workflow_examples(self):
        body = (ROOT / "docs" / "workflows.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```json\n(.*?)\n```", body, re.S)
        self.assertTrue(blocks)
        for block in blocks:
            request = json.loads(block)
            if "name" in request:
                args = request["arguments"]
                request = dict(schema=1, action=mcp.TOOL_ACTIONS[request["name"]],
                               profile=args.pop("profile"), params=args)
            self.assertNotIn(request["action"], mcp.WRITE_ACTIONS)
            self.check_example(request)

    def check_example(self, request):
        if not request["params"].keys() & {"source_file", "directory", "prepared_directory", "plan_file",
                                          "output_file", "output_directory"}:
            cli.validate(request)
            return
        with tempfile.TemporaryDirectory() as temp:
            params = request["params"]
            for key in ("output_directory", "source_file", "directory", "prepared_directory", "plan_file", "output_file"):
                if key in params:
                    params[key] = str(Path(temp) / Path(params[key]).name)
            for key in ("directory", "prepared_directory"):
                if key in params:
                    Path(params[key]).mkdir()
            if "source_file" in params:
                Path(params["source_file"]).touch()
            cli.validate(request)
