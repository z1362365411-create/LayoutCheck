"""Against the shipped binary GDS files, check each teaching case with hand-derived areas."""
import json
from pathlib import Path
import sys
import unittest

import klayout.db as db
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from density import engines


def load(kind):
    layout = db.Layout()
    layout.read(str(ROOT / "examples" / (kind + ".gds")))
    data = json.loads((ROOT / "examples" / (kind + ".json")).read_text(encoding="utf-8"))
    assert layout.top_cell().name == data["top"]
    return layout, layout.top_cell(), data["cases"]


class AnalysisExamples(unittest.TestCase):
    def test_density_atlas(self):
        layout, cell, cases = load("density")
        # Numerator/denominator (µm²), independent of the tile engine and manifest.
        areas = {
            "D01": (100, 100), "D02": (0, 100), "D03": (25, 100),
            "D04": (6 * 4 * 2 - 3 * 4, 60), "D05": (40 + 40 - 16, 100),
            "D06": ((4 + 2) ** 2, 100), "D07": ((4 - 2) ** 2, 100),
            "D08": (6, 9 * 6), "D09": (5 * .05, 1), "D10": (5 * .01, 1),
            "D11": (.5 * 10 * 10, 100), "D12": (100 - 36, 100),
        }
        self.assertCountEqual([case["id"] for case in cases], areas)
        expected_maps = {"D01": 1, "D02": 0, "D03": [[1, 0], [0, 0]],
                         "D08": [[0, 0, 1], [0, 0, 1]], "D09": .25, "D10": .05,
                         "D11": [[1, .5], [.5, 0]]}
        for case in cases:
            with self.subTest(case=case["id"]):
                matrix = engines.compute_density_tiles_exact_from_layout(
                    layout, cell, layout.dbu, case["layers"], case["bbox"],
                    *case["tile"], bias_um=case["bias"])
                filled, domain = areas[case["id"]]
                percent = 100 * filled / domain
                self.assertAlmostEqual(case["reference"]["coverage_pct"], percent)
                actual = engines.coverage_from_matrix(matrix, case["bbox"], *case["tile"])
                self.assertAlmostEqual(actual, percent, places=6)
                if case["id"] in expected_maps:
                    np.testing.assert_allclose(matrix, expected_maps[case["id"]], atol=1e-9)

    def test_area_atlas(self):
        layout, cell, cases = load("area")
        areas = {"A01": (5 ** 2, 10 ** 2), "A02": (3 * 5 + 5 * 3, 100),
                 "A03": (24 + 24 - 12, 60 + 60 - 40), "A04": (16 * 2 - 4, 64),
                 "A05": (4 * 6, 6 * 8), "A06": (4, 0), "A07": (36, 16),
                 "A08": (5 * .01, 1)}
        self.assertCountEqual([case["id"] for case in cases], areas)
        for case in cases:
            with self.subTest(case=case["id"]):
                actual = engines.compute_area_tiles_from_layout(
                    layout, cell, layout.dbu, case["layers"], case["base_layers"],
                    case["bbox"], bias_um=case["bias"], tile_w=.8, tile_h=.7)
                target, base = areas[case["id"]]
                self.assertAlmostEqual(actual["target_area"], target)
                self.assertAlmostEqual(actual["base_area"], base)
                reference = case["reference"]
                self.assertAlmostEqual(reference["target_um2"], target)
                self.assertAlmostEqual(reference["base_um2"], base)
                if base:
                    self.assertAlmostEqual(actual["ratio"], 100 * target / base)
                    self.assertAlmostEqual(reference["ratio_pct"], 100 * target / base)
                else:
                    self.assertIsNone(reference["ratio_pct"])
                    self.assertAlmostEqual(actual["base_area"], 0)
                    self.assertIn("n/a", case["expected"])


if __name__ == "__main__":
    unittest.main()
