"""JB composition semantics and lossless hierarchical coordinate conversion."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from drc_workflow import _klayout_executable
from jdv.engine import (
    JobdeckError, hierarchy_shape_count, inspect_input, output_grid,
    parse_jobdeck, resolve_pattern,
)


BASE = """SLICE TEST,17
OPTION PA,M
CHIP ASYM,(1,ABCDEFG-HI-00,AD=0.0005)
ROWS 22000/12500
END
"""

MULTI = """SLICE MULTI,17
OPTION PA,M
MTITLE 1,Level One
MTITLE 2,Level Two
CHIP COMMON,(A,COMMON.00,AD=0.01)
ROWS 500/500
CHIP MA,(1,FIRST.00,AD=0.005,SF=2),
$ (2M,SECOND.00,AD=0.01,SF=0.5)
ROWS 2000,2,1000/1000,2,1000
ROWS 5000/3000
END
"""


class JobdeckParser(unittest.TestCase):
    def test_multiple_patterns_share_rows_and_keep_independent_parameters(self):
        deck = parse_jobdeck(MULTI)
        first, second = deck["chips"][1:]
        self.assertEqual((first["id"], second["id"]), ("MA", "MA"))
        self.assertEqual((first["pattern_index"], second["pattern_index"]), (1, 2))
        self.assertEqual((first["level"], second["level"]), ("1", "2"))
        self.assertIs(first["rows"], second["rows"])
        self.assertEqual(len(first["rows"]), 5)
        self.assertEqual((first["ad_um"], first["sf"], first["mirror"]), (.005, 2, False))
        self.assertEqual((second["ad_um"], second["sf"], second["mirror"]), (.01, .5, True))
        invalid = [
            MULTI.replace("(2M,", "(1M,"),
            MULTI.replace("(2M,", "(AM,"),
            MULTI.replace("END", "CHIP MA,(2,THIRD.00,AD=0.01)\nROWS 1/1\nEND"),
            MULTI.replace("$ (2M,", "$ unexpected (2M,"),
        ]
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(JobdeckError):
                parse_jobdeck(text)

    def test_available_levels_exclude_missing_dependencies_and_their_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "COMMON.00").touch()
            (root / "SECOND.00").touch()
            job = root / "multi.JB"
            job.write_text(MULTI.replace("AD=0.005,SF=2", "AD=1e-15,SF=2"), encoding="utf-8")
            info = inspect_input(job)
            self.assertEqual(info["declared_levels"], [1, 2])
            self.assertEqual(info["available_levels"], [2])
            self.assertEqual(info["excluded_levels"],
                             [{"level": 1, "missing_references": ["FIRST.00"]}])
            self.assertEqual(info["placements"], 6)
            self.assertEqual(info["output_dbu_um"], .0005)
            self.assertEqual(info["level_titles"], {"1": ["Level One"], "2": ["Level Two"]})
            self.assertEqual([Path(p["file"]).name for p in info["patterns"]],
                             ["COMMON.00", "SECOND.00"])
            (root / "COMMON.00").unlink()
            with self.assertRaisesRegex(JobdeckError, "COMMON.00"):
                inspect_input(job)

    def test_ambiguous_reference_is_rejected_even_for_an_incomplete_level(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("COMMON.00", "SECOND.00", "PATTA1.00", "PATT-A1-00.00"):
                (root / name).touch()
            text = MULTI.replace("FIRST.00", "PATT-A1-00").replace(
                "END", "CHIP MISSING,(1,ABSENT.00,AD=0.01)\nROWS 5/5\nEND")
            job = root / "multi.JB"
            job.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(JobdeckError, "found 2"):
                inspect_input(job)

    def test_y_x_arrays_and_half_address_grid(self):
        deck = parse_jobdeck(BASE.replace("22000/12500", "0.1,3,0.1/12500,2,3"))
        self.assertEqual([(r["x"], r["y"]) for r in deck["chips"][0]["rows"]],
                         [(12500, .1), (12503, .1), (12500, .2),
                          (12503, .2), (12500, .3), (12503, .3)])
        self.assertTrue(deck["mirror"])
        self.assertEqual(output_grid(deck), .00025)

    def test_local_mirror_scale_continuation_and_trailer(self):
        deck = parse_jobdeck(BASE.replace("ASYM,(", "ASYM,\n$ (")
                            .replace("(1,", "(2M,")
                            .replace("AD=0.0005", "AD=0.0005,SF=0.8") + "1\n1\n")
        self.assertEqual(len(deck["trailer"]), 2)
        chip = deck["chips"][0]
        self.assertEqual((chip["level"], chip["mirror"], chip["sf"]), ("2", True, .8))
        self.assertEqual(output_grid(deck), .0002)

    def test_direct_names_and_ambiguous_aliases(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "Abcdefghi.00"
            original.touch()
            self.assertEqual(resolve_pattern(root, "ABCDEFG-HI-00"), original)
            (root / "ABCDEFG-HI-00.00").touch()
            with self.assertRaises(JobdeckError):
                resolve_pattern(root, "ABCDEFG-HI-00")
            direct = root / "中文 图形.01"
            direct.touch()
            self.assertEqual(resolve_pattern(root, direct.name), direct)

    def test_inspection_requires_selection_and_checks_references(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "one.JB"
            first.write_text(BASE, encoding="utf-8")
            with self.assertRaises(JobdeckError):
                inspect_input(root)
            (root / "ABCDEFGHI.00").write_bytes(b"not decoded during inspection")
            info = inspect_input(root)
            self.assertEqual(info["placements"], 1)
            self.assertEqual(len(info["patterns"]), 1)
            second = root / "two.jb"
            second.write_text(BASE, encoding="utf-8")
            info = inspect_input(root)
            self.assertIsNone(info["jobdeck"])
            self.assertEqual(len(info["jobdecks"]), 2)
            self.assertEqual(info["patterns"], [])

    def test_unsupported_or_incomplete_jobs_are_rejected(self):
        cases = [
            BASE.replace("PA,M", "PA,Z"), BASE.replace("(1,", "(1R,"),
            BASE.replace("AD=0.0005", "AD=0"), BASE.replace("AD=0.0005", "SF=1"),
            BASE.replace("AD=0.0005", "AD=nan"), BASE.replace(",17", ",14"),
            BASE.replace("22000/12500", "1,2.5,3/5"),
            BASE.replace("END", "ROTATE 90\nEND"), BASE.replace("END", ""),
        ]
        for source in cases:
            with self.subTest(source=source), self.assertRaises(JobdeckError):
                parse_jobdeck(source)

    def test_compact_shape_and_irregular_instance_arrays_are_counted(self):
        import klayout.db as db
        with tempfile.TemporaryDirectory() as folder:
            original = db.Layout()
            layer = original.layer(1, 0)
            child = original.create_cell("CHILD")
            for i in range(200):
                x, y = (i % 20) * 4, (i // 20) * 4
                child.shapes(layer).insert(db.Box(x, y, x + 1, y + 1))
            top = original.create_cell("TOP")
            for i in range(10):
                top.insert(db.CellInstArray(child.cell_index(), db.Trans(i * i * 1000, 0)))
            path = Path(folder) / "arrays.oas"
            original.write(str(path))
            compact = db.Layout(False)
            compact.read(str(path))
            self.assertFalse(compact.is_editable())
            self.assertTrue(any(i.size() > 1 and not i.is_regular_array()
                                for i in compact.top_cell().each_inst()))
            self.assertEqual(hierarchy_shape_count(compact.top_cell(), compact.find_layer(1, 0)),
                             2000)

    def test_subresolution_and_half_grid_center_survive_both_formats(self):
        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("Desktop KLayout required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            # Synthetic streams exercise largest-source adoption plus the
            # reader/move_tree/writer path with the MEBES coordinate contract.
            script = root / "check.py"
            script.write_text("""
import json, sys
from pathlib import Path
import pya
sys.path.insert(0, PROJECT)
from jdv.engine import convert
root = Path(WORK)
source = pya.Layout()
source.dbu = 0.0005
data = source.layer(1, 0)
border = source.layer(65000, 0)
cell = source.create_cell('SUBRES')
cell.shapes(data).insert(pya.Box(1, 1, 13, 19))
top = source.create_cell('MEBES_TOP')
top.shapes(border).insert(pya.Box(0, 0, 9, 11))
top.insert(pya.CellInstArray(cell.cell_index(), pya.ICplxTrans(.1, 0, False, 1, 1)))
stream = root / 'raw.gds'
source.write(str(stream))
stream.rename(root / 'ABCDEFGHI.00')
small = pya.Layout()
small.dbu = .005
small_top = small.create_cell('SMALL_TOP')
small_top.shapes(small.layer(1, 0)).insert(pya.Box(1, 1, 2, 2))
small_top.shapes(small.layer(65000, 0)).insert(pya.Box(0, 0, 10, 10))
small_stream = root / 'small.gds'
small.write(str(small_stream))
small_stream.rename(root / 'SMALL.00')
assert (root/'ABCDEFGHI.00').stat().st_size > (root/'SMALL.00').stat().st_size
job = root / 'test.JB'
first = 'CHIP SMALL,(1,SMALL.00,AD=0.005)' + chr(10) + 'ROWS 10000/10000' + chr(10)
job.write_text(DECK.replace('CHIP ASYM', first + 'CHIP ASYM'), encoding='utf-8')
for extension in ('oas', 'gds'):
    destination = root / ('out_' + extension + '.' + extension)
    messages = []
    report = convert(job, destination, progress=messages.append)
    assert messages[0] == 'Read ABCDEFGHI.00', messages
    assert 'Move pattern hierarchy: ABCDEFGHI.00' not in messages
    assert 'Move pattern hierarchy: SMALL.00' in messages
    assert [Path(p['file']).name for p in report['patterns']] == ['SMALL.00', 'ABCDEFGHI.00']
    assert [p['chip'] for p in report['placements']] == ['SMALL', 'ASYM']
    result = pya.Layout(False)
    result.read(str(destination))
    assert result.dbu == .00025
    iterator = result.cell('MASK_L1').begin_shapes_rec(result.find_layer(1, 0))
    # local [1.1,1.1;2.3,2.9] raw addresses, centred on [4.5,5.5],
    # translated to (12500,22000), then globally mirrored at x=76200.
    expected = [139900.0011, 21999.9978, 139900.0017, 21999.9987]
    boxes = []
    while not iterator.at_end():
        box = iterator.dtrans() * iterator.shape().dbox
        boxes.append([box.left, box.bottom, box.right, box.top])
        iterator.next()
    assert len(boxes) == 2, boxes
    assert any(max(abs(a-b) for a,b in zip(actual,expected)) < 1e-9 for actual in boxes), boxes
    assert report['validation']['round_trip_passed']
(root/'passed.txt').write_text('OK')
""".replace("PROJECT", repr(str(ROOT))).replace("WORK", repr(str(root)))
                              .replace("DECK", repr(BASE)), encoding="utf-8")
            result = subprocess.run(
                [str(executable), "-b", "-r", str(script)],
                env=dict(os.environ, KLAYOUT_HOME=str(root / "home")),
                capture_output=True, timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertTrue((root / "passed.txt").exists(), result.stderr.decode(errors="replace"))

    def test_native_multi_level_patterns_are_placed_independently(self):
        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("Desktop KLayout required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "multi.py"
            script.write_text("""
import sys
from pathlib import Path
import pya
sys.path.insert(0, PROJECT)
from jdv.engine import convert
root=Path(WORK)
for name,dbu,bounds,box in [
    ('COMMON',.01,(0,0,100,100),(10,20,30,50)),
    ('FIRST',.005,(0,0,100,200),(10,30,30,60)),
    ('SECOND',.01,(0,0,200,100),(20,20,70,80)),
]:
    source=pya.Layout()
    source.dbu=dbu
    top=source.create_cell('TOP')
    top.shapes(source.layer(65000,0)).insert(pya.Box(*bounds))
    top.shapes(source.layer(1,0)).insert(pya.Box(*box))
    stream=root/(name+'.gds')
    source.write(str(stream))
    stream.rename(root/(name+'.00'))
job=root/'multi.JB'
job.write_text(DECK,encoding='utf-8')
positions=[(1000,2000),(2000,2000),(1000,3000),(2000,3000),(3000,5000)]
common=[151900.2,499.7,151900.4,500.0]
expected={
  1:[common]+[[152400-x+.2,y-.7,152400-x+.4,y-.4] for x,y in positions],
  2:[common]+[[152400-x-.4,y-.15,152400-x-.15,y+.15] for x,y in positions],
}
for extension in ('oas','gds'):
    output=root/('full_'+extension+'.'+extension)
    report=convert(job,output)
    assert report['available_levels']==[1,2] and report['excluded_levels']==[]
    assert report['output_options'] == (
        {'format':'OASIS','compression_level':1,'write_cblocks':True,'recompress':False}
        if extension == 'oas' else {'format':'GDS2','defaults':True})
    assert report['validation']['placements_actual']==12
    assert [(p['chip'],p['pattern_index'],p['level']) for p in report['placements']] == (
        [('COMMON',1,1),('COMMON',1,2)]+[('MA',1,1)]*5+[('MA',2,2)]*5)
    layout=pya.Layout(False)
    layout.read(str(output))
    assert sorted(c.name for c in layout.top_cells())==['MASK_L1','MASK_L2']
    for level in (1,2):
        iterator=layout.cell('MASK_L'+str(level)).begin_shapes_rec(layout.find_layer(1,0))
        boxes=[]
        while not iterator.at_end():
            box=iterator.dtrans()*iterator.shape().dbox
            boxes.append([box.left,box.bottom,box.right,box.top])
            iterator.next()
        assert len(boxes)==6,(level,boxes)
        for actual,wanted in zip(sorted(boxes),sorted(expected[level])):
            assert max(abs(a-b) for a,b in zip(actual,wanted))<1e-8,(level,actual,wanted)
    layout._destroy()
(root/'FIRST.00').unlink()
output=root/'available_only.oas'
report=convert(job,output)
assert report['available_levels']==[2]
assert report['excluded_levels']==[{'level':1,'missing_references':['FIRST.00']}]
assert len(report['jobdeck']['chips'])==3
assert report['validation']['placements_actual']==6
assert [Path(p['file']).name for p in report['patterns']]==['COMMON.00','SECOND.00']
layout=pya.Layout(False)
layout.read(str(output))
assert [c.name for c in layout.top_cells()]==['MASK_L2']
(root/'passed.txt').write_text('OK')
""".replace("PROJECT", repr(str(ROOT))).replace("WORK", repr(str(root)))
                              .replace("DECK", repr(MULTI)), encoding="utf-8")
            result = subprocess.run(
                [str(executable), "-b", "-r", str(script)],
                env=dict(os.environ, KLAYOUT_HOME=str(root / "home")),
                capture_output=True, timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertTrue((root / "passed.txt").exists(), result.stderr.decode(errors="replace"))


if __name__ == "__main__":
    unittest.main()
