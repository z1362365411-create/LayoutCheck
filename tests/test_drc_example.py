"""Verify the shipped DRC preset against its GDS using KLayout's Ruby engine."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import klayout.db as db
import klayout.rdb as rdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drc_workflow import _klayout_executable, export_script
from rules import CHECK_TYPES, RELATIONS, RuleModel, default_relation


class DrcBoard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = ROOT / "examples"
        cls.data = json.loads((cls.example / "drc.json").read_text(encoding="utf-8"))
        cls.rules = [RuleModel.from_dict(item) for item in cls.data["rules"]]
        cls.cases = {c["rule_name"]: c for c in cls.data["cases"]}

    def test_all_types_and_relations_have_isolated_named_cells(self):
        ly = db.Layout()
        ly.read(str(self.example / "drc.gds"))
        self.assertEqual(ly.top_cell().name, "LAYOUTCHECK_DRC")
        self.assertEqual(len(self.cases), len(self.rules))
        self.assertEqual(set(CHECK_TYPES), {r.check_type for r in self.rules})
        relations = {r.relations.get(key, default_relation(key, r.check_type))
                     for r in self.rules for key in r.params}
        self.assertEqual(set(RELATIONS), relations)
        for r in self.rules:
            c = self.cases[r.rule_name]
            self.assertTrue(r.enabled and c["expected"])
            self.assertEqual(r.check_type, c["check_type"])
            cell = ly.cell(c["cell"])
            self.assertIsNotNone(cell)
            for layer_spec in r.layers:
                idx = ly.find_layer(*map(int, layer_spec.split("/")))
                self.assertIsNotNone(idx)
                self.assertFalse(cell.shapes(idx).is_empty())

    def test_ruby_output_contains_markers_only_in_fail_columns(self):
        try:
            exe = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("KLayout executable required for Ruby integration")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gds = root / "board.gds"
            shutil.copyfile(self.example / "drc.gds", gds)
            deck = export_script(self.rules, root / "rules.drc")
            result = subprocess.run(
                [str(exe), "-b", "-r", str(deck), "-rd", "input=" + str(gds)],
                cwd=root, env=dict(os.environ, KLAYOUT_HOME=str(root)),
                timeout=90, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            reports = list(root.glob("*.lyrdb"))
            self.assertEqual(len(reports), 1)
            self.assertTrue(list(root.glob("*.log")))
            report = rdb.ReportDatabase("layouts")
            report.load(str(reports[0]))
            self.assertEqual(len(list(report.each_category())), 42)
            seen = set()
            for category in report.each_category():
                name = category.name()
                rule_name = name.partition(" (")[0]
                seen.add(rule_name)
                case = self.cases[rule_name]
                x, y = case["origin_um"]
                markers = list(report.each_item_per_category(category.rdb_id()))
                self.assertTrue(markers, f"No violations for {name}")
                for marker in markers:
                    for v in marker.each_value():
                        if v.is_polygon():
                            box = v.polygon().bbox()
                        elif v.is_edge_pair():
                            box = v.edge_pair().bbox()
                        else:
                            self.assertTrue(v.is_edge(), name)
                            box = v.edge().bbox()
                        self.assertGreaterEqual(box.left, x - 1, name)
                        self.assertLess(box.right, x + case["pass_from_local_x_um"], name)
                        self.assertGreaterEqual(box.bottom, y - 1, name)
                        self.assertLessEqual(box.top, y + 4.1, name)
            self.assertEqual(seen, set(self.cases))


if __name__ == "__main__":
    unittest.main()
