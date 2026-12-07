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
    parse_jobdeck, resolve_pattern, validate_stream_envelope,
    _destination_path, _publish_exclusive,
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
    def test_stream_completion_rejects_truncation_and_invalid_headers(self):
        import klayout.db as db
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            layout = db.Layout(False)
            top = layout.create_cell('TOP')
            top.shapes(layout.layer(1, 0)).insert(db.Box(0, 0, 100, 200))
            for extension in ('oas', 'gds'):
                output = root / ('mask.' + extension)
                layout.write(str(output))
                self.assertTrue(validate_stream_envelope(output)['end_record_valid'])
                data = output.read_bytes()
                for damaged in (data[:-1], data[:-16], b'bad!' + data[4:], data[:8]):
                    output.write_bytes(damaged)
                    with self.subTest(extension=extension, size=len(damaged)), self.assertRaises(JobdeckError):
                        validate_stream_envelope(output)

    def test_exclusive_publish_never_replaces_an_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage, target = root / 'partial.oas', root / 'mask.oas'
            stage.write_bytes(b'new result')
            target.write_bytes(b'old result')
            with self.assertRaises(FileExistsError):
                _publish_exclusive(stage, target)
            self.assertEqual(target.read_bytes(), b'old result')
            self.assertEqual(stage.read_bytes(), b'new result')
            next_target = root / 'mask_2.oas'
            self.assertEqual(_publish_exclusive(stage, next_target), next_target)
            self.assertFalse(stage.exists())
            self.assertEqual(next_target.read_bytes(), b'new result')

    def test_destination_keeps_leaf_link_inside_requested_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            outside = root / 'other'
            outside.mkdir()
            link = root / 'mask.oas'
            try:
                link.symlink_to(outside / 'missing.oas')
            except OSError:
                self.skipTest('Creating symbolic links requires Windows developer mode')
            self.assertEqual(_destination_path(link), root / 'mask.oas')
            self.assertTrue(os.path.lexists(_destination_path(link)))
            with self.assertRaises(FileExistsError):
                stage = root / 'partial.oas'
                stage.write_bytes(b'new result')
                _publish_exclusive(stage, link)
            self.assertFalse((outside / 'missing.oas').exists())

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

    def test_title_orient_accepts_both_parameter_orders(self):
        for level in ('A', '2'):
            for kind in ('MTITLE', 'NTITLE', 'TTITLE'):
                for angle in (0, 90, 180, 270):
                    parameters = (f'TITLEROT={angle},LOC=9000,20000',
                                  f'LOC=9000,20000,TITLEROT={angle}')
                    for params in parameters:
                        with self.subTest(level=level, kind=kind, parameters=params):
                            command = f'ORIENT {level},{kind},{params}'
                            deck = parse_jobdeck(BASE.replace('CHIP ASYM', command + '\nCHIP ASYM'))
                            orient, = deck['title_orients']
                            self.assertEqual(orient, {'level': level, 'kind': kind,
                                'angle': angle, 'x': 9000.0, 'y': 20000.0, 'line': 3})
        deck = parse_jobdeck(BASE.replace('CHIP ASYM',
            'ORIENT  A,MTITLE,LOC=9000,20000,TITLEROT=90\n'
            'ORIENT  A,NTITLE,LOC=5000,14000,TITLEROT=90\nCHIP ASYM'))
        self.assertEqual([(o['kind'], o['x'], o['y'], o['angle']) for o in deck['title_orients']],
                         [('MTITLE', 9000, 20000, 90), ('NTITLE', 5000, 14000, 90)])

    def test_title_orient_rejects_unknown_duplicate_missing_or_invalid_parameters(self):
        cases = [
            'LOC=9000,20000', 'TITLEROT=90',
            'LOC=9000,TITLEROT=90', 'LOC=9000,20000,30000,TITLEROT=90',
            'LOC=9000,20000,TITLEROT=90,TITLEROT=90',
            'TITLEROT=90,LOC=9000,20000,LOC=9000,20000',
            'LOC=9000,20000,ROT=90', 'TITLEROT=90,POSITION=9000,20000',
            'LOC=9000,20000,TITLEROT=90,EXTRA=1',
            'TITLEROT=45,LOC=9000,20000', 'LOC=9000,20000,TITLEROT=-90',
            'LOC=9000,20000,TITLEROT=360', 'LOC=9000,20000,TITLEROT=90.0',
            'LOC=9000,20000,TITLEROT=nan', 'TITLEROT=90,LOC=nan,20000',
            'LOC=9000,inf,TITLEROT=90', 'TITLEROT=90,LOC=,20000',
        ]
        for params in cases:
            with self.subTest(parameters=params), self.assertRaisesRegex(JobdeckError, 'JB line 3:'):
                parse_jobdeck(BASE.replace('CHIP ASYM', 'ORIENT A,MTITLE,' + params + '\nCHIP ASYM'))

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
    report = convert(job, destination, progress=messages.append, validation='full')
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
    assert report['validation']['level'] == 'full' and report['validation']['passed']
    assert all('sha256' in pattern for pattern in report['patterns'])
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

    def test_native_import_reorganization_fallback_and_real_geometry_failures(self):
        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("Desktop KLayout required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "import_validation.py"
            script.write_text("""
import sys
from pathlib import Path
import pya
sys.path.insert(0, PROJECT)
import jdv.engine as engine
root=Path(WORK).resolve()
for name,boxes in [('MARK',[(0,0,10,10),(40,40,60,60),(90,90,100,100)]),
                   ('SEED',[(i*2,0,i*2+1,1) for i in range(100)])]:
    layout=pya.Layout(False)
    layout.dbu=.001
    cell=layout.create_cell(name)
    cell.shapes(layout.layer(65000,0)).insert(pya.Box(0,0,200,200))
    for box in boxes:
        cell.shapes(layout.layer(1,0)).insert(pya.Box(*box))
    stream=root/(name+'.gds')
    layout.write(str(stream))
    stream.rename(root/(name+'.00'))
    layout._destroy()
assert (root/'SEED.00').stat().st_size>(root/'MARK.00').stat().st_size
job=root/'mask.JB'
job.write_text('SLICE TEST,17\\nOPTION PA,M\\nCHIP SEED,(1,SEED.00,AD=0.001)\\nROWS 1000/1000\\nCHIP MARK,(1,MARK.00,AD=0.001)\\nROWS 2000/2000\\nEND\\n',encoding='utf-8')
original_read=engine._read_pattern
reads=[]
def reorganized(*args,**kwargs):
    source,top,info=original_read(*args,**kwargs)
    reads.append(Path(args[1]).name)
    if Path(args[1]).name=='MARK.00' and reads.count('MARK.00')==1:
        # Model native compact-record splitting independently of the expanded
        # geometry. The real MEBES regression is verified on the user's copy.
        info['stored_shapes']=1
    return source,top,info
engine._read_pattern=reorganized
report=engine.convert(job,root/'mask.oas',progress=lambda message:None)
engine._read_pattern=original_read
assert reads==['SEED.00','MARK.00','MARK.00'],reads
assert report['validation']['source_import_validated']
assert report['validation']['source_import_stored_counts_match'] is False
assert report['validation']['source_import_expanded_fallbacks']==['MARK.00']
mark=next(p for p in report['patterns'] if Path(p['file']).name=='MARK.00')
assert mark['import_validation']=={'method':'expanded_count_and_bounds',
    'stored_before':1,'stored_after':3,'bbox_dbu':[0,0,100,100],'expanded_shapes':3}
path=root/'MARK.00'
source,top,info=original_read(pya,path,lambda message:None)
target=pya.Layout(False)
target.dbu=source.dbu
raw=target.create_cell('RAW')
raw.move_tree(top)
source._destroy()
layer=target.find_layer(1,0)
def unexpected(*args,**kwargs):
    raise AssertionError('Normal stored-count validation unexpectedly expanded or reread geometry')
old_count=engine.hierarchy_shape_count
engine._read_pattern=unexpected
engine.hierarchy_shape_count=unexpected
assert engine._validate_moved_pattern(pya,path,raw,layer,info,3,lambda message:None)['method']=='stored_records'
engine._read_pattern=original_read
engine.hierarchy_shape_count=old_count
compact_info=dict(info,stored_shapes=1)
# Deleting only an interior shape preserves bounds but must fail the fallback.
raw.shapes(layer).clear()
raw.shapes(layer).insert(pya.Box(0,0,10,10))
raw.shapes(layer).insert(pya.Box(90,90,100,100))
assert raw.bbox(layer)==pya.Box(0,0,100,100)
try:
    engine._validate_moved_pattern(pya,path,raw,layer,compact_info,2,lambda message:None)
except engine.JobdeckError as error:
    assert 'Expanded shape count changed' in str(error),str(error)
else:
    raise AssertionError('A lost interior shape was accepted')
raw.shapes(layer).insert(pya.Box(40,40,60,60))
# The geometry remains unchanged, but a modified source cannot be a reference.
with path.open('ab') as stream:
    stream.write(b'changed')
try:
    engine._validate_moved_pattern(pya,path,raw,layer,compact_info,3,lambda message:None)
except engine.JobdeckError as error:
    assert 'changed before import validation' in str(error),str(error)
else:
    raise AssertionError('Modified reference source was accepted')
raw.shapes(layer).insert(pya.Box(110,110,120,120))
try:
    engine._validate_moved_pattern(pya,path,raw,layer,compact_info,4,lambda message:None)
except engine.JobdeckError as error:
    assert 'bounds changed' in str(error),str(error)
else:
    raise AssertionError('Changed coordinates were accepted')
target._destroy()
(root/'passed.txt').write_text('OK')
""".replace("PROJECT", repr(str(ROOT))).replace("WORK", repr(str(root))), encoding="utf-8")
            result = subprocess.run(
                [str(executable), "-b", "-r", str(script)],
                env=dict(os.environ, KLAYOUT_HOME=str(root / "home")),
                capture_output=True, timeout=45,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
            self.assertTrue((root / "passed.txt").exists(), result.stderr.decode(errors="replace"))

    def test_native_fast_conversion_reuses_inspection_and_publishes_exclusively(self):
        try:
            executable = _klayout_executable()
        except FileNotFoundError:
            self.skipTest("Desktop KLayout required")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            script = root / "fast.py"
            script.write_text("""
import json, sys
from pathlib import Path
import pya
sys.path.insert(0, PROJECT)
import jdv.engine as engine
root=Path(WORK).resolve()
source=pya.Layout(False)
source.dbu=.001
top=source.create_cell('TOP')
top.shapes(source.layer(65000,0)).insert(pya.Box(0,0,100,100))
top.shapes(source.layer(1,0)).insert(pya.Box(1,2,30,40))
stream=root/'source.gds'
source.write(str(stream))
stream.rename(root/'ABCDEFGHI.00')
source._destroy()
job=root/'job.JB'
job.write_text(DECK,encoding='utf-8')
inspection=engine.inspect_input(job)
intended=root/'job_check.oas'
intended.write_bytes(b'existing user output')
try:
    engine.convert(job,intended)
except engine.JobdeckError:
    pass
else:
    raise AssertionError('Default convert would overwrite an existing output')
old_inspect,old_count,old_hash=engine.inspect_input,engine.hierarchy_shape_count,engine.sha256
def unexpected(*args,**kwargs):
    raise AssertionError('Fast conversion repeated inspection or expanded-shape traversal')
def small_hash(path):
    assert path.suffix.lower()=='.jb','Fast conversion reread the full pattern for hashing'
    return old_hash(path)
engine.inspect_input=unexpected
engine.hierarchy_shape_count=unexpected
engine.sha256=small_hash
native_layout=pya.Layout
reads=[]
class CountedLayout(native_layout):
    def read(self,path,*args):
        reads.append(Path(path).name)
        return super().read(path,*args)
pya.Layout=CountedLayout
stage=root/('.layoutcheck-'+'1'*32+'.partial.oas')
report_path=root/'cache'/'job_check.report.json'
actual=root/'job_check_2.oas'
publications=[]
def publish(temporary,destination):
    assert temporary==stage and destination==intended
    assert engine.validate_stream_envelope(temporary)['end_record_valid']
    publications.append(temporary)
    return engine._publish_exclusive(temporary,actual)
report=engine.convert(job,intended,inspection=inspection,temporary_path=stage,
                      report_path=report_path,publish=publish)
assert reads==['ABCDEFGHI.00'],reads
assert len(publications)==1 and not stage.exists()
assert intended.read_bytes()==b'existing user output'
assert report['output']==str(actual) and report['output_bytes']==actual.stat().st_size
assert json.loads(report_path.read_text(encoding='utf-8'))==report
assert report['validation']['passed'] and report['validation']['level']=='structural'
assert report['validation']['round_trip_passed'] is False
assert report['validation']['source_sha256_computed'] is False
assert 'after_readback' not in report['validation']
assert all('hierarchical_shapes' not in item for item in report['validation']['before_export'].values())
pya.Layout=native_layout
engine.inspect_input,engine.hierarchy_shape_count,engine.sha256=old_inspect,old_count,old_hash
result=pya.Layout(False)
result.read(str(actual))
assert result.cell('MASK_L1') is not None
result._destroy()
# A stream-completion failure must happen before publishing anything.
old_validate=engine.validate_stream_envelope
def broken(path):
    raise engine.JobdeckError('simulated incomplete stream')
engine.validate_stream_envelope=broken
calls=[]
try:
    engine.convert(job,root/'broken.oas',inspection=inspection,
                   publish=lambda *args:calls.append(args))
except engine.JobdeckError as error:
    assert 'incomplete' in str(error)
else:
    raise AssertionError('Incomplete stream was accepted')
assert not calls and not (root/'broken.oas').exists() and not (root/'broken.report.json').exists()
engine.validate_stream_envelope=old_validate
# Metadata inspection reused after a source change is rejected before any read.
with (root/'ABCDEFGHI.00').open('ab') as f:
    f.write(b'changed')
try:
    engine.convert(job,root/'stale.oas',inspection=inspection)
except engine.JobdeckError as error:
    assert 'changed after inspection' in str(error)
else:
    raise AssertionError('Stale source inspection was accepted')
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
    assert report['validation']['level']=='structural' and report['validation']['passed']
    assert report['validation']['native_writer_completed']
    assert report['validation']['stream_envelope']['end_record_valid']
    assert report['validation']['round_trip_passed'] is False
    assert 'after_readback' not in report['validation']
    assert all('sha256' not in pattern for pattern in report['patterns'])
    assert report['available_levels']==[1,2] and report['excluded_levels']==[]
    assert report['output_options'] == (
        {'format':'OASIS','compression_level':0,'write_cblocks':True,'recompress':False}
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
