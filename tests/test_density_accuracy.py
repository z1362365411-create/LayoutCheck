"""Analytical checks against saved GDS geometry, including sub-grid tile edges.

Run with a Python that has klayout.db and numpy:
    python -m unittest discover -s LayoutCheck/tests
"""
from pathlib import Path
import sys
import tempfile
import unittest

import klayout.db as db
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from density import engines


class DensityAccuracy(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "细线.gds"
        self.layout = db.Layout()
        self.layout.dbu = 0.001  # micrometres per DBU
        self.cell = self.layout.create_cell("TOP")
        self.target = self.layout.layer(1, 0)
        self.base = self.layout.layer(2, 0)

    def check(self, bbox, tile, expected_area, expected_density=None, parallel=False, bias=0.0):
        self.layout.write(str(self.path))
        layout = db.Layout()
        layout.read(str(self.path))
        cell = layout.top_cell()
        source = (layout, cell, layout.dbu)
        a, b = [(1, 0)], [(2, 0)]
        expected_base = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
        expected_ratio = 100 * expected_area / expected_base
        density = engines.compute_density_tiles_exact_from_layout(
            *source, a, bbox, *tile, bias_um=bias)
        area = engines.compute_area_tiles_from_layout(
            *source, a, b, bbox=bbox, tile_w=tile[0], tile_h=tile[1], bias_um=bias)
        if parallel:
            args = dict(n_workers=2, python_exe=sys.executable, bias_um=bias)
            par_density = engines.compute_density_tiles_exact_parallel(
                str(self.path), cell.name, a, bbox, *tile, **args)
            par_area = engines.compute_area_tiles_parallel(
                str(self.path), cell.name, a, b, bbox, *tile, **args)
            np.testing.assert_allclose(par_density, density, rtol=1e-7)
            np.testing.assert_allclose(par_area["target_matrix"], area["target_matrix"], rtol=1e-7)
            self.assertAlmostEqual(par_area["target_area"], expected_area, delta=2e-12)
            self.assertAlmostEqual(par_area["ratio"], expected_ratio, delta=1e-7)
        self.assertAlmostEqual(area["target_area"], expected_area, delta=2e-12)
        self.assertAlmostEqual(area["base_area"], expected_base, delta=2e-12)
        self.assertAlmostEqual(area["ratio"], expected_ratio, delta=1e-7)
        self.assertAlmostEqual(engines.coverage_from_matrix(density, bbox, *tile),
                               expected_ratio, delta=2e-6)
        self.assertAlmostEqual(100 * engines.exact_coverage(*source, a, bbox, bias),
                               expected_ratio, delta=2e-8)
        np.testing.assert_allclose(density, area["target_matrix"], atol=5e-8)
        np.testing.assert_allclose(area["base_matrix"], 1, atol=1e-9)
        if expected_density is not None:
            np.testing.assert_allclose(density, expected_density, atol=5e-8)

    def test_hierarchical_50_nm_grating(self):
        leaf = self.layout.create_cell("LINE")
        leaf.shapes(self.target).insert(db.Box(0, 0, 50, 1000))
        self.cell.insert(db.CellInstArray(leaf.cell_index(), db.Trans(),
                         db.Vector(200, 0), db.Vector(0, 1000), 5, 1))
        self.cell.shapes(self.base).insert(db.Box(0, 0, 1000, 1000))
        self.check((0, 0, 1, 1), (0.2, 0.113), 0.25, 0.25)

    def test_one_nm_line_near_reticle_edge(self):
        # 1 nm wide x 200 nm long in a 200 x 200 nm window.
        origin = 100_000_000
        self.cell.shapes(self.target).insert(db.Box(origin, -200, origin + 1, 0))
        self.cell.shapes(self.base).insert(db.Box(origin, -200, origin + 200, 0))
        self.check((100_000, -0.2, 100_000.2, 0), (0.05, 0.07), 0.0002)

    def test_half_dbu_square_triangle(self):
        self.cell.shapes(self.target).insert(db.Polygon([db.Point(0, 0), db.Point(1, 0), db.Point(0, 1)]))
        self.cell.shapes(self.base).insert(db.Box(0, 0, 2, 2))
        self.check((0, 0, 0.002, 0.002), (0.001, 0.001), 0.5e-6, [[0.5, 0], [0, 0]], parallel=True)

    def test_diagonal_straddles_tiles(self):
        # Height interpolates as 5*(1-x/10) DBU; integrating over [0,3],
        # [3,6], [6,9], [9,10] gives 12.75, 8.25, 3.75, 0.25 DBU².
        self.cell.shapes(self.target).insert(db.Polygon([db.Point(0, 0), db.Point(10, 3), db.Point(0, 5)]))
        self.cell.shapes(self.base).insert(db.Box(0, 0, 10, 5))
        self.check((0, 0, 0.01, 0.005), (0.003, 0.005), 25e-6, [[0.85, 0.55, 0.25, 0.05]])

    def test_crossing_oblique_rails_union(self):
        # Projected widths 7 and 5 nm, length 70 nm. The strips' relative
        # slope is 23/70, so their overlap is 7*5/(23/70) nm².
        for points in [[(0, 0), (70, 6), (70, 13), (0, 7)],
                       [(0, 16), (70, -1), (70, 4), (0, 21)]]:
            self.cell.shapes(self.target).insert(db.Polygon([db.Point(x, y) for x, y in points]))
        self.cell.shapes(self.base).insert(db.Box(0, -1, 70, 21))
        area = (70 * (5 + 7) - 7 * 5 * 70 / 23) * 1e-6
        self.check((0, -0.001, 0.07, 0.021), (0.01175, 0.00725), area, parallel=True)

    def test_fractional_tile_boundaries_and_small_edge_tile(self):
        self.cell.shapes(self.target).insert(db.Box(0, 0, 10, 10))
        self.cell.shapes(self.base).insert(db.Box(0, 0, 10, 10))
        self.check((0.00025, 0.00025, 0.00975, 0.00975), (0.0015, 0.0015),
                   0.0095**2, 1.0, parallel=True)

    def test_bias_grows_outside_strip_into_range(self):
        self.cell.shapes(self.target).insert(db.Box(-3, 2, -1, 4))
        self.cell.shapes(self.base).insert(db.Box(-5, -5, 15, 15))
        self.check((0, 0, 0.01, 0.01), (0.004, 0.004), 6e-6, bias=0.002)
