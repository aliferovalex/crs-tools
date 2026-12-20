"""Cross-check the published evidence matrix without connecting to a repository."""
import importlib.util
import json
from functools import lru_cache
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stderr
from io import StringIO

from crs_tools.metadata import metadata_structure


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_commit_coverage", ROOT / "tools/build_commit_coverage.py")
coverage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(coverage)


class CommitCoverageTests(unittest.TestCase):
    def test_published_tables_match_schema_and_generator(self):
        classes = metadata_structure.classes()
        top = {"Configuration", *(item["xml_name"] for item in classes["Configuration"]["collections"])}
        for path, content in coverage.render().items():
            self.assertEqual(path.read_text(encoding="utf-8"), content, path)
            for url in re.findall(r"\]\(([^ )]+)\)", content):
                target, _, anchor = url.partition("#")
                dest = (path.parent / target) if target else path
                self.assertTrue(dest.is_file(), (path, url))
                if anchor:
                    self.assertIn(anchor, headings(dest.resolve()), (path, url))
            if path.name not in ("extensions.md", "configuration.md"):
                continue
            scopes = ["CF"] if path.name == "configuration.md" else ["CFE", "adopted"]
            for scope in scopes:
                section = content.split("## " + coverage.TITLES[scope] + "\n", 1)[1].split("\n## ", 1)[0]
                for title, keys in (("Корень и верхний уровень", top),
                                    ("Дочерние и внешние классы", set(classes) - top)):
                    text = section.split("### " + title + "\n", 1)[1].split("\n### ", 1)[0]
                    rows = [line.split("|")[1:-1] for line in text.splitlines() if line.startswith("| `")]
                    self.assertCountEqual([row[0].strip(" `") for row in rows], keys)
                    for row in rows:
                        self.assertEqual(len(row), 1 + (scope != "CF") + len(coverage.SCOPES[scope]))
                        self.assertTrue(all(cell.strip() for cell in row))

    def test_scope_and_origin_are_independent(self):
        data = json.loads(coverage.REGISTRY.read_text(encoding="utf-8"))
        cells, _ = coverage.load_evidence(data, set(metadata_structure.classes()), coverage.DOCS / "research")
        self.assertTrue({"П", "К"} <= cells["CF", "Catalog", "rename"].keys())
        self.assertIn("С", cells["CF", "Document", "rename"])
        selected = [row for row in data["evidence"] if row["scope"] == "CF"]
        cf, _ = coverage.load_evidence(dict(platform=[], evidence=selected),
                                       set(metadata_structure.classes()), coverage.DOCS / "research")
        self.assertNotIn(("CFE", "Document", "rename"), cf)
        self.assertNotIn(("adopted", "Document", "rename"), cf)
        self.assertEqual(set(cells["CFE", "CommonForm", "resource"]), {"П", "С"})
        self.assertIn("О", cells["adopted", "CalculationRegister", "children"])
        self.assertIn("П", cells["adopted", "CalculationRegister", "children"])
        self.assertNotIn(("CF", "CalculationRegister", "children"), cells)

    def test_invalid_facts_are_rejected(self):
        row = dict(scope="CF", classes=["Catalog"], operations=["edit"],
                   level="П", source="coverage-classes#catalog")
        invalid = [[dict(row, **change)] for change in (
            dict(classes=["Missing"]), dict(scope="other"), dict(operations=["adopt"]),
            dict(level="other"), dict(level="Г"), dict(source="coverage-classes#missing"),
            dict(source="../secrets#file"))]
        invalid.extend([[], [row, row], [row, dict(row, level="н/п")]])
        for facts in invalid:
            with self.subTest(facts=facts), self.assertRaises(ValueError):
                coverage.load_evidence(dict(platform=[], evidence=facts), {"Catalog"}, coverage.DOCS / "research")

    def test_native_request_does_not_imply_server_confirmation_for_crs(self):
        fact = dict(scope="CF", classes=["Catalog"], operations=["rename"],
                    source="coverage-classes#catalog")
        data = dict(platform=[], evidence=[dict(fact, level="П"),
                                           dict(fact, level="К", note="Нативный запрос")])
        cells, _ = coverage.load_evidence(data, {"Catalog"}, coverage.DOCS / "research")
        self.assertEqual(set(cells["CF", "Catalog", "rename"]), {"К", "П"})
        self.assertEqual(coverage.counts(cells, "CF", "rename"), "П 1 · К 1")

    def test_check_does_not_overwrite_a_stale_page(self):
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "matrix.md"
            page.write_bytes(b"old")
            with patch.object(coverage, "render", return_value={page: "new"}), \
                    patch.object(sys, "argv", ["build_commit_coverage.py", "--check"]), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit) as result:
                coverage.main()
            self.assertEqual(result.exception.code, 2)
            self.assertEqual(page.read_bytes(), b"old")


@lru_cache(maxsize=None)
def headings(path):
    return set(coverage.anchors(path.read_text(encoding="utf-8")))
