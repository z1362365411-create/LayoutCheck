"""One missing density slab must fail the calculation and release every worker."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import klayout.db as db
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from density import engines


class DensityWorkers(unittest.TestCase):
    def test_reject_partial_failure_then_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "full.gds"
            layout = db.Layout()
            layout.dbu = 0.001
            cell = layout.create_cell("TOP")
            cell.shapes(layout.layer(1, 0)).insert(db.Box(0, 0, 4, 4))
            layout.write(str(path))
            launched = []
            start_worker = engines._launch_slab

            def fail_second(runtime, script, spec, spec_path, result_path):
                if spec["row0"] > 0:
                    spec = dict(spec, path=str(path.with_name("missing.gds")))
                proc = start_worker(runtime, script, spec, spec_path, result_path)
                launched.append((proc, Path(result_path).parent))
                return proc

            def calculate():
                return engines.compute_density_tiles_exact_parallel(
                    str(path), "TOP", [(1, 0)], (0, 0, 0.004, 0.004), 0.001, 0.001,
                    n_workers=2, python_exe=sys.executable)

            with patch.object(engines, "_launch_slab", fail_second):
                with self.assertRaisesRegex(RuntimeError, "rows 2"):
                    calculate()
            self.assertEqual(len(launched), 2)
            for proc, tmp in launched:
                self.assertIsNotNone(proc.poll())
                self.assertTrue(proc.stderr.closed)
                self.assertFalse(tmp.exists())
            np.testing.assert_array_equal(calculate(), np.ones((4, 4)))
