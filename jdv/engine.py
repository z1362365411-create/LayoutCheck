"""Read the supported MEBES jobdeck subset using desktop KLayout's reader.

Only the explicitly supported JB subset is accepted. Unknown geometry commands
are errors, not skipped. All source files are read-only.
"""
import hashlib
import json
import math
import os
from fractions import Fraction
import re
import time
from uuid import uuid4
from pathlib import Path


class JobdeckError(ValueError):
    pass


class MissingPatternError(JobdeckError):
    pass


def number(value):
    result = float(value)
    if not math.isfinite(result):
        raise JobdeckError('Non-finite number: ' + value)
    return result


def axis_values(value):
    """ROWS axis: position or position,count,pitch, in micrometres."""
    parts = [v.strip() for v in value.split(',')]
    if len(parts) == 1:
        return [number(parts[0])]
    if len(parts) != 3:
        raise JobdeckError('Expected position or position,count,pitch: ' + value)
    start, count, pitch = map(number, parts)
    if count != int(count) or not 1 <= count <= 100000:
        raise JobdeckError('Invalid array count: ' + value)
    exact_start, exact_pitch = Fraction(parts[0]), Fraction(parts[2])
    return [float(exact_start + i * exact_pitch) for i in range(int(count))]


def _chip_pattern(fields, chip_id, line_no, rows, index):
    fields = [value.strip() for value in fields.split(',')]
    if len(fields) < 3:
        raise JobdeckError('CHIP must explicitly specify AD')
    level = re.fullmatch(r'(A|[1-9]\d*)(M?)', fields[0], re.I)
    if not level:
        raise JobdeckError('Unsupported level/transform (including reverse tone): ' + fields[0])
    reference = fields[1]
    if reference.startswith(('"', "'")) and reference.endswith(reference[0]):
        reference = reference[1:-1]
    if not reference or reference in ('.', '..') or re.search(r'[\x00-\x1f\\/:*?"<>|,()]', reference):
        raise JobdeckError('Invalid pattern reference: ' + fields[1])
    params = {}
    for field in fields[2:]:
        key, sep, value = field.partition('=')
        key = key.strip().upper()
        if not sep or key not in ('AD', 'SF') or key in params:
            raise JobdeckError('Unsupported or duplicate CHIP parameter: ' + field)
        params[key] = number(value)
        if params[key] <= 0:
            raise JobdeckError('AD and SF must be positive')
    if 'AD' not in params:
        raise JobdeckError('Missing explicit AD')
    return {'id': chip_id, 'pattern_index': index, 'level': level[1].upper(),
            'mirror': bool(level[2]), 'reference': reference,
            'ad_um': params['AD'], 'sf': params.get('SF', 1.0),
            'rows': rows, 'line': line_no}


def parse_jobdeck(text):
    deck = {'chips': [], 'titles': [], 'title_orients': [], 'options': [],
            'trailer': [], 'mirror': False, 'slice': None, 'name': None}
    logical = []
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('*'):
            continue
        if line.startswith('$'):
            if not logical:
                raise JobdeckError('Continuation without command')
            prev_no, prev = logical.pop()
            logical.append((prev_no, prev + ' ' + line[1:].strip()))
        else:
            logical.append((line_no, line))
    current = None
    ended = False
    ids = set()
    for line_no, line in logical:
        try:
            if ended:
                # Some mask-shop exports append tape trailer records after END.
                if line != '1':
                    raise JobdeckError('Unexpected data after END: ' + line)
                deck['trailer'].append({'line': line_no, 'text': line})
                continue
            head = line.split(None, 1)[0].upper()
            body = line[len(head):].strip()
            if head == 'SLICE':
                match = re.fullmatch(r'([^,]+),\s*(\d+)', body)
                if not match or deck['slice'] is not None:
                    raise JobdeckError('Invalid or repeated SLICE')
                deck['name'], code = match.groups()
                deck['slice'] = int(code)
                if deck['slice'] != 17:
                    raise JobdeckError('Only SLICE 17 (152400 um square) is supported')
            elif head == 'OPTION':
                if current is not None:
                    raise JobdeckError('OPTION after CHIP is not supported')
                for opt in body.upper().split(','):
                    opt = opt.strip()
                    if opt not in ('PA', 'M'):
                        raise JobdeckError('Unsupported OPTION: ' + opt)
                    deck['options'].append(opt)
                deck['mirror'] = 'M' in deck['options']
            elif head == 'RETICLE':
                if body:
                    raise JobdeckError('RETICLE with arguments is not supported')
                deck['reticle'] = True
            elif head in ('MTITLE', 'TTITLE', 'NTITLE'):
                match = re.fullmatch(r'(A|[1-9]\d*),\s*(.+)', body, re.I)
                if not match:
                    raise JobdeckError('Unsupported title syntax: ' + line)
                deck['titles'].append({'kind': head, 'level': match[1].upper(),
                                       'text': match[2], 'line': line_no})
            elif head == 'ORIENT':
                match = re.fullmatch(
                    r'(A|[1-9]\d*),\s*(MTITLE|TTITLE|NTITLE),\s*(.+)',
                    body, re.I)
                if not match:
                    raise JobdeckError('Only title ORIENT is supported: ' + line)
                level, kind, parameters = match.groups()
                rotation = r'TITLEROT=(?P<angle>0|90|180|270)'
                location = r'LOC=(?P<x>[^,]+),(?P<y>[^,]+)'
                # Both writer conventions are valid. Match the complete pair
                # so duplicate, missing and unknown parameters remain errors.
                values = (re.fullmatch(rotation + r',\s*' + location, parameters, re.I)
                          or re.fullmatch(location + r',\s*' + rotation, parameters, re.I))
                if not values:
                    raise JobdeckError('Title ORIENT requires one LOC=x,y and one TITLEROT=0/90/180/270: ' + line)
                deck['title_orients'].append({'level': level.upper(), 'kind': kind.upper(),
                    'angle': int(values['angle']), 'x': number(values['x']),
                    'y': number(values['y']), 'line': line_no})
            elif head == 'CHIP':
                match = re.fullmatch(r'([^,]+),\s*(.+)', body)
                if not match or not re.fullmatch(
                        r'\([^()]*\)(?:\s*,?\s*\([^()]*\))*\s*,?', match[2]):
                    raise JobdeckError('Invalid CHIP pattern list: ' + line)
                chip_id, patterns = match.groups()
                chip_id = chip_id.strip()
                if not chip_id or chip_id.upper() in ids:
                    raise JobdeckError('Duplicate CHIP ID: ' + chip_id)
                ids.add(chip_id.upper())
                # A CHIP's subsequent ROWS belong to every level-specific
                # pattern in its parenthesized list, including $ continuations.
                current = []
                members = [_chip_pattern(fields, chip_id, line_no, current, index)
                           for index, fields in enumerate(re.findall(r'\(([^()]*)\)', patterns), 1)]
                member_levels = [p['level'] for p in members]
                if len(set(member_levels)) != len(member_levels):
                    raise JobdeckError('Duplicate mask level within CHIP: ' + chip_id)
                if len(members) > 1 and 'A' in member_levels:
                    raise JobdeckError('Mixing A and explicit levels within one CHIP is not supported: ' + chip_id)
                deck['chips'].extend(members)
            elif head == 'ROWS':
                if current is None or body.count('/') != 1:
                    raise JobdeckError('ROWS requires a CHIP and Y/X syntax')
                y_part, x_part = body.split('/')
                ys, xs = axis_values(y_part), axis_values(x_part)
                if len(ys) * len(xs) + len(current) > 100000:
                    raise JobdeckError('More than 100000 placements in a CHIP')
                current.extend({'x': x, 'y': y, 'line': line_no} for y in ys for x in xs)
            elif head == 'END' and not body:
                ended = True
            else:
                raise JobdeckError('Unsupported command: ' + line)
        except (ValueError, OverflowError) as exc:
            raise JobdeckError('JB line {}: {}'.format(line_no, exc)) from exc
    if not ended or deck['slice'] is None or not deck['chips']:
        raise JobdeckError('Missing SLICE, CHIP or END')
    for chip in deck['chips']:
        if not chip['rows']:
            raise JobdeckError('CHIP has no ROWS: ' + chip['id'])
    if len(deck['trailer']) > 2:
        raise JobdeckError('Unexpected tape trailer length')
    deck['plate_um'] = [152400.0, 152400.0]
    return deck


def resolve_pattern(directory, reference):
    """Match literal filenames first, then MEBES disk notation, never fuzzy-match."""
    directory = Path(directory)
    available = [p for p in directory.iterdir() if p.is_file()]
    exact = [p for p in available if p.name.casefold() == reference.casefold()]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise JobdeckError('Ambiguous filename: ' + reference)
    names = set()
    match = re.fullmatch(r'(.+)-([^-]+)-([^-]+)', reference)
    if match:
        names.add((match[1] + match[2] + '.' + match[3]).casefold())
    if not Path(reference).suffix:
        names.add((reference + '.00').casefold())
    files = [p for p in available if p.name.casefold() in names]
    if len(files) != 1:
        error = MissingPatternError if not files else JobdeckError
        raise error('Pattern {}: expected exactly one file, found {} ({})'.format(
            reference, len(files), ', '.join([reference, *sorted(names)])))
    return files[0]


def output_grid(deck):
    """Keep placement coordinates and half-address BORDER centres exact."""
    values = [Fraction("0.001")]
    values.extend(Fraction(str(v)) for v in deck['plate_um'])
    for chip in deck['chips']:
        values.append(Fraction(str(chip['ad_um'])) * Fraction(str(chip['sf'])) / 2)
        for row in chip['rows']:
            values.extend(Fraction(str(row[k])) for k in ('x', 'y'))
    for title in deck['title_orients']:
        values.extend(Fraction(str(title[k])) for k in ('x', 'y'))
    denominator = math.lcm(*(v.denominator for v in values))
    divisor = math.gcd(*(v.numerator * (denominator // v.denominator) for v in values))
    grid = Fraction(divisor, denominator)
    if max(deck['plate_um']) / grid > 2147483647:
        raise JobdeckError('The exact placement grid exceeds 32-bit layout coordinates. '
                           'Check AD, SF and ROWS values.')
    return float(grid)


def _active_deck(deck, levels):
    selected = {'A', *(str(level) for level in levels)}
    return dict(deck, **{key: [item for item in deck[key] if item['level'] in selected]
                         for key in ('chips', 'titles', 'title_orients')})


def _file_stamp(path):
    stat = Path(path).stat()
    return {'bytes': stat.st_size, 'mtime_ns': stat.st_mtime_ns}


def inspect_input(path):
    """Inspect only JB text and file metadata, without loading pattern geometry."""
    path = Path(path).expanduser().resolve()
    if path.is_dir():
        candidates = sorted((p for p in path.iterdir()
                             if p.is_file() and p.suffix.lower() == '.jb'),
                            key=lambda p: p.name.casefold())
        if not candidates:
            raise JobdeckError('This directory contains no .JB file.')
    elif path.is_file() and path.suffix.lower() == '.jb':
        candidates = [path]
    else:
        raise JobdeckError('Choose an existing .JB file or its directory.')
    result = {'jobdecks': [str(p) for p in candidates], 'jobdeck': None,
              'deck': None, 'patterns': [], 'placements': 0, 'total_bytes': 0,
              'warnings': [], 'declared_levels': [], 'available_levels': [],
              'excluded_levels': [], 'level_titles': {}}
    if len(candidates) != 1:
        return result
    path = candidates[0]
    job_stamp = _file_stamp(path)
    deck = parse_jobdeck(path.read_text(encoding='utf-8-sig'))
    if _file_stamp(path) != job_stamp:
        raise JobdeckError('Jobdeck changed while reading: ' + str(path))
    resolved, missing = {}, set()
    for chip in deck['chips']:
        reference = chip['reference']
        if reference in resolved or reference in missing:
            continue
        try:
            resolved[reference] = resolve_pattern(path.parent, reference)
        except MissingPatternError:
            missing.add(reference)
    levels = deck_levels(deck)
    excluded, available = [], []
    for level in levels:
        required = [c['reference'] for c in deck['chips'] if c['level'] in ('A', str(level))]
        absent = list(dict.fromkeys(ref for ref in required if ref in missing))
        if absent:
            excluded.append({'level': level, 'missing_references': absent})
        else:
            available.append(level)
    omissions = ['Level {} 缺少图形引用 {}，已跳过该层。'.format(
        item['level'], '、'.join(item['missing_references'])) for item in excluded]
    if not available:
        raise JobdeckError('没有可完整拼接的 mask level。\n' + '\n'.join(omissions))
    active = _active_deck(deck, available)
    patterns = {}
    for chip in active['chips']:
        source = resolved[chip['reference']]
        patterns.setdefault(str(source), {'reference': chip['reference'],
                            'file': str(source), **_file_stamp(source)})
    result.update(jobdeck=str(path), jobdeck_stat=job_stamp, deck=deck,
                  patterns=list(patterns.values()),
                  resolved_references={c['reference']: str(resolved[c['reference']])
                                       for c in active['chips']},
                  declared_levels=levels, available_levels=available, excluded_levels=excluded,
                  level_titles={str(level): [t['text'] for t in deck['titles']
                                            if t['kind'] == 'MTITLE' and t['level'] in ('A', str(level))]
                                for level in levels},
                  placements=sum(len(c['rows']) * (len(available) if c['level'] == 'A' else 1)
                                 for c in active['chips']),
                  total_bytes=sum(p['bytes'] for p in patterns.values()),
                  output_dbu_um=output_grid(active),
                  warnings=omissions + [
                      'Shows exposed pattern geometry at mask scale; final mask tone is not inferred.',
                      'Writer-generated titles are inspection annotations, not exact writer glyphs.',
                  ])
    return result


def deck_levels(deck):
    return sorted({int(c['level']) for c in deck['chips'] if c['level'] != 'A'}
                  | {int(t['level']) for t in deck['titles'] + deck['title_orients']
                     if t['level'] != 'A'}) or [1]


def sha256(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def box_list(box):
    return [box.left, box.bottom, box.right, box.top]


def hierarchy_shape_count(cell, layer, memo=None):
    if memo is None:
        memo = {}
    index = cell.cell_index()
    if index not in memo:
        # Non-editable layouts retain shape arrays. size() counts storage
        # records, so stream their members once per cell without flattening.
        # Instance.size() also covers OASIS irregular repetition arrays.
        memo[index] = sum(1 for _ in cell.shapes(layer).each()) + sum(
            hierarchy_shape_count(inst.cell, layer, memo) * inst.size()
            for inst in cell.each_inst())
    return memo[index]


def centered_transform(pya, bounds, scale, mirror):
    local = pya.DCplxTrans(scale, 180 if mirror else 0, mirror, 0, 0)
    center = bounds.center()
    offset = local * pya.DVector(-center.x, -center.y)
    return pya.DCplxTrans(scale, 180 if mirror else 0, mirror, offset.x, offset.y)


def _read_pattern(pya, source_path, emit, full_validation=False):
    stamp = _file_stamp(source_path)
    emit('Read {}'.format(source_path.name))
    options = pya.LoadLayoutOptions()
    options.mebes_produce_boundary = True
    options.mebes_boundary_layer = 65000
    options.mebes_boundary_datatype = 0
    options.mebes_data_layer = 1
    options.mebes_data_datatype = 0
    options.mebes_num_stripes_per_cell = 64
    options.mebes_invert = False
    options.mebes_subresolution = True
    source = pya.Layout(False)
    source.read(str(source_path), options)
    if len(source.top_cells()) != 1:
        raise JobdeckError('Expected one MEBES top cell: ' + source_path.name)
    top = source.top_cell()
    boundary_layer = source.find_layer(65000, 0)
    if boundary_layer is None:
        raise JobdeckError('MEBES declared boundary not available: ' + source_path.name)
    bounds = top.dbbox(boundary_layer)
    if bounds.empty() or bounds.width() <= 0 or bounds.height() <= 0:
        raise JobdeckError('Invalid MEBES declared boundary')
    data_layer = source.find_layer(1, 0)
    if data_layer is None or top.dbbox(data_layer).empty():
        raise JobdeckError('No pattern geometry: ' + source_path.name)
    emit('Count source storage records: {}'.format(source_path.name))
    stored_shapes = sum(c.shapes(data_layer).size() for c in source.each_cell())
    info = {'file': str(source_path), **stamp, 'reader_dbu_um': source.dbu,
            'declared_extent_um': box_list(bounds),
            'actual_data_bbox_um': box_list(top.dbbox(data_layer)),
            'actual_data_bbox_dbu': box_list(top.bbox(data_layer)),
            'declared_extent_dbu': box_list(top.bbox(boundary_layer)),
            'stored_shapes': stored_shapes}
    if full_validation:
        emit('Hash source file: {}'.format(source_path.name))
        info['sha256'] = sha256(source_path)
    if _file_stamp(source_path) != stamp:
        raise JobdeckError('Pattern changed while reading: ' + str(source_path))
    source.delete_layer(boundary_layer)
    return source, top, info


def _validate_moved_pattern(pya, source_path, raw, layer, info, moved_stored, emit):
    """Validate imported geometry without expanding normal shape arrays.

    Native move_tree can split compressed records without changing shapes.
    Only that uncommon case rereads the reference and counts array members.
    The caller releases the emptied source layout before invoking this helper.
    """
    moved_bounds = box_list(raw.bbox(layer))
    if moved_bounds != info['actual_data_bbox_dbu']:
        raise JobdeckError('Pattern bounds changed during import: ' + source_path.name)
    result = {'method': 'stored_records', 'stored_before': info['stored_shapes'],
              'stored_after': moved_stored, 'bbox_dbu': moved_bounds}
    if info['stored_shapes'] == moved_stored:
        return result
    emit('Validate expanded shapes after storage reorganization: {}'.format(source_path.name))
    stamp = {key: info[key] for key in ('bytes', 'mtime_ns')}
    if _file_stamp(source_path) != stamp:
        raise JobdeckError('Pattern changed before import validation: ' + str(source_path))
    reference, reference_top, reference_info = _read_pattern(pya, source_path, emit)
    try:
        if ({key: reference_info[key] for key in stamp} != stamp
                or reference_info['actual_data_bbox_dbu'] != moved_bounds):
            raise JobdeckError('Reference pattern changed during import validation: ' + source_path.name)
        expected = hierarchy_shape_count(reference_top, reference.find_layer(1, 0))
        actual = hierarchy_shape_count(raw, layer)
        if expected != actual:
            raise JobdeckError('Expanded shape count changed during import: {} ({} -> {})'.format(
                source_path.name, expected, actual))
        result.update(method='expanded_count_and_bounds', expanded_shapes=actual)
        return result
    finally:
        reference._destroy()


def validate_stream_envelope(path):
    """Check native-writer completion, not geometry or a full stream readback.

    KLayout's OASIS writer emits a 256-byte END record with a long-zero
    padding string and validation scheme 0; GDS2 ends with ENDLIB. See
    src/plugins/streamers/oasis/db_plugin/dbOASISWriter.cc in KLayout.
    Only the first 16 and last 256 bytes are read, regardless of layout size.
    """
    path = Path(path)
    size = path.stat().st_size
    with path.open('rb') as stream:
        header = stream.read(16)
        stream.seek(max(0, size - 256))
        trailer = stream.read(256)
    if path.suffix.lower() == '.oas':
        valid = (size > 272 and header.startswith(b'%SEMI-OASIS\r\n\x01')
                 and len(trailer) == 256 and trailer[0] == 2
                 and trailer[-16:-2] == b'\x80' * 14 and trailer[-2:] == b'\0\0')
        format_name = 'OASIS'
    elif path.suffix.lower() == '.gds':
        valid = (size > 16 and size % 2 == 0 and header[:4] == b'\0\x06\0\x02'
                 and trailer[-4:] == b'\0\x04\x04\0')
        format_name = 'GDS2'
    else:
        raise JobdeckError('Unsupported output stream extension: ' + path.suffix)
    if not valid:
        raise JobdeckError('Incomplete or invalid native output stream: ' + str(path))
    return {'format': format_name, 'bytes': size, 'header_valid': True,
            'end_record_valid': True, 'geometry_readback': False}


def _publish_exclusive(temporary, output_path):
    if os.name == 'nt':
        temporary.rename(output_path)  # Windows rename fails if the target exists.
    else:
        os.link(temporary, output_path)  # Atomic creation, never replace a target.
        temporary.unlink()
    return output_path


def _destination_path(path):
    """Canonicalize the directory without following an existing leaf link."""
    path = Path(path).expanduser()
    return path.parent.resolve() / path.name


def convert(job_path, output_path, progress=None, *, validation='fast',
            inspection=None, temporary_path=None, report_path=None, publish=None):
    """Compose a layout; fast checks writer completion without full readback.

    ``validation='full'`` additionally hashes each source and performs the
    original geometry-count/bounding-box round trip. A caller may reuse its
    metadata inspection and supply an exclusive publishing callback returning
    the final path. Input streams are never modified.
    """
    import pya

    started = time.time()
    if validation not in ('fast', 'full'):
        raise JobdeckError('Validation must be fast or full')
    full_validation = validation == 'full'
    job_path, output_path = Path(job_path).resolve(), _destination_path(output_path)
    if not job_path.is_file() or job_path.suffix.lower() != '.jb':
        raise JobdeckError('Input must be an existing .JB file')
    if output_path.suffix.lower() not in ('.gds', '.oas'):
        raise JobdeckError('Output extension must be .gds or .oas')
    if publish is None and os.path.lexists(output_path):
        raise JobdeckError('Output already exists; choose a new path: ' + str(output_path))
    report_path = (_destination_path(report_path) if report_path is not None
                   else output_path.with_suffix('.report.json'))
    if os.path.lexists(report_path):
        raise JobdeckError('Report already exists; choose a new path: ' + str(report_path))
    temporary = (_destination_path(temporary_path) if temporary_path is not None else
                 output_path.with_name(output_path.stem + '.' + uuid4().hex + '.partial' + output_path.suffix))
    if (temporary.parent != output_path.parent or temporary == output_path
            or temporary.suffix.lower() != output_path.suffix.lower() or os.path.lexists(temporary)):
        raise JobdeckError('Temporary output must be a new file beside the intended output')
    inspection = inspect_input(job_path) if inspection is None else inspection
    if (Path(inspection.get('jobdeck') or '').resolve() != job_path
            or inspection.get('jobdeck_stat') != _file_stamp(job_path)):
        raise JobdeckError('Jobdeck changed after inspection; inspect the input again')
    for pattern in inspection['patterns']:
        if _file_stamp(pattern['file']) != {key: pattern[key] for key in ('bytes', 'mtime_ns')}:
            raise JobdeckError('Pattern changed after inspection: ' + pattern['file'])
    levels = inspection['available_levels']
    deck = _active_deck(inspection['deck'], levels)
    sources = {reference: Path(path) for reference, path in inspection['resolved_references'].items()}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    if not hasattr(pya.LoadLayoutOptions(), 'mebes_produce_boundary'):
        raise JobdeckError('This KLayout build does not include the MEBES reader. Use Windows desktop KLayout.')

    emit = progress or (lambda message: print(message, flush=True))
    report = {'status': 'running', 'purpose': 'inspection only', 'source_jobdeck': str(job_path),
              'jobdeck_sha256': sha256(job_path), 'output': str(output_path),
              'klayout_version': pya.Application.instance().version(), 'jobdeck': inspection['deck'],
              'declared_levels': inspection['declared_levels'], 'available_levels': levels,
              'excluded_levels': inspection['excluded_levels'], 'level_titles': inspection['level_titles'],
              'patterns': [], 'placements': [], 'warnings': [],
              'validation': {'level': 'full' if full_validation else 'structural',
                             'passed': False, 'round_trip_passed': False}}
    report['warnings'].extend([
        'All required pattern files for the available mask levels are reconstructed; original GDS cell names and process layers cannot be recovered from MEBES.',
        'MTITLE/TTITLE/NTITLE are recorded as inspection annotations on layer 902/0, not exact mask-writer glyph geometry. Device-generated date/time/serial text is unavailable.',
        'Layer 1/0 contains exposed pattern geometry, not a simulation of the final clear/dark mask after processing.',
        'Placement is based on the MEBES declared BORDER, not the bounding box of occupied geometry.',
    ])
    report['warnings'].extend(warning for warning in inspection['warnings'] if warning.startswith('Level '))
    if deck['trailer']:
        report['warnings'].append('Recorded and ignored the trailing standalone 1 records after END.')
    # Adopt the largest source database itself. Native cross-layout transfers
    # retain repository allocations and can nearly double the largest pattern's
    # memory even when move_tree clears the source shapes progressively.
    unique_sources = list(dict.fromkeys(sources.values()))
    source_numbers = {str(path): i for i, path in enumerate(unique_sources, 1)}
    largest = max(unique_sources, key=lambda path: path.stat().st_size)
    layout, largest_raw, largest_info = _read_pattern(pya, largest, emit, full_validation)
    largest_info['import_validation'] = {'method': 'adopted_source',
        'stored_before': largest_info['stored_shapes'], 'stored_after': largest_info['stored_shapes'],
        'bbox_dbu': largest_info['actual_data_bbox_dbu']}
    emit('Use largest pattern as layout: {}'.format(largest.name))
    largest_raw.name = 'RAW_{:02d}_{}'.format(source_numbers[str(largest)], largest.stem)[:32]
    # Reinterpret raw integer coordinates once; AD/SF is applied only by the
    # pattern wrappers, including the reader's subresolution hierarchy.
    layout.dbu = inspection['output_dbu_um']
    data_li = layout.layer(pya.LayerInfo(1, 0, 'PATTERN_DATA'))
    border_li = layout.layer(pya.LayerInfo(901, 0, 'PATTERN_EXTENTS_GUIDE'))
    plate_li = layout.layer(pya.LayerInfo(900, 0, 'PLATE_OUTLINE_GUIDE'))
    title_li = layout.layer(pya.LayerInfo(902, 0, 'JB_TEXT_ANNOTATIONS'))
    assemblies = {level: layout.create_cell('JB_BEFORE_MIRROR_L{}'.format(level)) for level in levels}
    main_tops = {level: layout.create_cell('MASK_L{}'.format(level)) for level in levels}
    raw_cache = {str(largest): (largest_raw, largest_info)}
    placed_cache = {}
    reported_sources = set()
    for chip in deck['chips']:
        source_path = sources[chip['reference']]
        source_key = str(source_path)
        if source_key not in raw_cache:
            src, src_top, source_info = _read_pattern(pya, source_path, emit, full_validation)
            raw = layout.create_cell('RAW_{:02d}_{}'.format(
                source_numbers[source_key], source_path.stem)[:32])
            # move_tree normally rescales integer coordinates to the destination
            # grid. Preserve all raw coordinates and reader-created subresolution
            # instances, then apply AD/SF once at the wrapper level. Native
            # move_tree clears each source cell/layer after transferring its
            # shapes, avoiding a second full copy of a large MEBES pattern.
            src.dbu = layout.dbu
            emit('Move pattern hierarchy: {}'.format(source_path.name))
            raw.move_tree(src_top)
            # Release native source repositories before an exceptional reference
            # reread; retaining them can otherwise create a third large copy.
            src._destroy()
            emit('Count imported storage records: {}'.format(source_path.name))
            moved_shapes = sum(layout.cell(i).shapes(data_li).size()
                               for i in {raw.cell_index(), *raw.called_cells()})
            source_info['import_validation'] = _validate_moved_pattern(
                pya, source_path, raw, data_li, source_info, moved_shapes, emit)
            raw_cache[source_key] = (raw, source_info)
        raw, info = raw_cache[source_key]
        if source_key not in reported_sources:
            report['patterns'].append(info)
            reported_sources.add(source_key)
        emit('Place CHIP {}'.format(chip['id']))
        key = (source_key, chip['ad_um'], chip['sf'], chip['mirror'])
        if key not in placed_cache:
            scale = float(Fraction(str(chip['ad_um'])) * Fraction(str(chip['sf']))
                          / Fraction(str(layout.dbu)))
            bounds = pya.DBox(*(v * layout.dbu for v in info['declared_extent_dbu']))
            # First move the declared center to zero, then scale/mirror locally.
            transform = centered_transform(pya, bounds, scale, chip['mirror'])
            wrapper = layout.create_cell('PATTERN_{:02d}'.format(len(placed_cache) + 1))
            wrapper.insert(pya.DCellInstArray(raw.cell_index(), transform))
            guide = pya.DPath([pya.DPoint(bounds.left, bounds.bottom),
                pya.DPoint(bounds.right, bounds.bottom), pya.DPoint(bounds.right, bounds.top),
                pya.DPoint(bounds.left, bounds.top), pya.DPoint(bounds.left, bounds.bottom)], 1.0 / scale)
            wrapper.shapes(border_li).insert(guide.transformed(transform))
            placed_cache[key] = wrapper
        wrapper = placed_cache[key]
        for level in levels:
            if chip['level'] not in ('A', str(level)):
                continue
            for row in chip['rows']:
                assemblies[level].insert(pya.DCellInstArray(wrapper.cell_index(),
                    pya.DTrans(row['x'], row['y'])))
                final_x = deck['plate_um'][0] - row['x'] if deck['mirror'] else row['x']
                report['placements'].append({'chip': chip['id'], 'pattern_index': chip['pattern_index'],
                    'pattern': source_path.name,
                    'level': level, 'jb_line': row['line'], 'jb_center_um': [row['x'], row['y']],
                    'final_center_um': [final_x, row['y']], 'ad_um': chip['ad_um'],
                    'sf': chip['sf'], 'local_mirror_y': chip['mirror'],
                    'global_mirror_y': deck['mirror']})
    for level, assembly in assemblies.items():
        for orient in deck['title_orients']:
            if orient['level'] not in ('A', str(level)):
                continue
            contents = [t['text'] for t in deck['titles'] if t['kind'] == orient['kind']
                        and t['level'] in ('A', str(level))]
            if not contents:
                contents = ['[{}: writer-generated / unspecified]'.format(orient['kind'])]
            for text in contents:
                annotation = pya.DText(text, pya.DTrans(orient['angle'] // 90, False,
                    orient['x'], orient['y']))
                annotation.size = 1000
                assembly.shapes(title_li).insert(annotation)
        # OPTION M: mirror all pattern coordinates and shapes around x=W/2.
        global_transform = (pya.DCplxTrans(1, 180, True, deck['plate_um'][0], 0)
                            if deck['mirror'] else pya.DCplxTrans())
        main_tops[level].insert(pya.DCellInstArray(assembly.cell_index(), global_transform))
        w, h = deck['plate_um']
        main_tops[level].shapes(plate_li).insert(pya.DPath([
            pya.DPoint(0, 0), pya.DPoint(w, 0), pya.DPoint(w, h),
            pya.DPoint(0, h), pya.DPoint(0, 0)], 2.0))
    expected = sum(len(c['rows']) * (len(levels) if c['level'] == 'A' else 1) for c in deck['chips'])
    actual = sum(sum(1 for _ in c.each_inst()) for c in assemblies.values())
    if actual != expected:
        raise JobdeckError('Placement count mismatch')
    for level, top in main_tops.items():
        bounds = top.dbbox(data_li)
        if max(abs(v) for v in box_list(top.dbbox())) / layout.dbu > 2147483647:
            raise JobdeckError('GDS 32-bit coordinate range exceeded')
        if bounds.left < 0 or bounds.bottom < 0 or bounds.right > deck['plate_um'][0] or bounds.top > deck['plate_um'][1]:
            raise JobdeckError('Pattern extends outside SLICE 17: ' + str(bounds))
    report['validation']['input_files'] = len(raw_cache)
    report['validation']['placements_expected'] = expected
    report['validation']['placements_actual'] = actual
    report['validation']['source_import_stored_counts_match'] = all(
        info['import_validation']['stored_before'] == info['import_validation']['stored_after']
        for raw, info in raw_cache.values())
    report['validation']['source_import_validated'] = True
    report['validation']['source_import_expanded_fallbacks'] = [Path(info['file']).name
        for raw, info in raw_cache.values()
        if info['import_validation']['method'] == 'expanded_count_and_bounds']
    before = {str(level): {'bbox_um': box_list(top.dbbox(data_li))}
              for level, top in main_tops.items()}
    if full_validation:
        emit('Validate hierarchical shape counts before export')
        before_counts = {}
        for level, top in main_tops.items():
            before[str(level)]['hierarchical_shapes'] = hierarchy_shape_count(top, data_li, before_counts)
    report['validation']['before_export'] = before
    report['validation']['output_cells'] = layout.cells()
    report['validation']['output_dbu_um'] = layout.dbu
    emit('Write layout: {}'.format(output_path.name))
    if output_path.suffix.lower() == '.oas':
        # Skip the search for new repetitions. Keep existing arrays and
        # compressed blocks to limit both writing time and output size.
        save_options = pya.SaveLayoutOptions()
        save_options.set_format_from_filename(str(temporary))
        save_options.oasis_compression_level = 0
        save_options.oasis_write_cblocks = True
        save_options.oasis_recompress = False
        report['output_options'] = {'format': 'OASIS', 'compression_level': 0,
                                   'write_cblocks': True, 'recompress': False}
        layout.write(str(temporary), save_options)
    else:
        report['output_options'] = {'format': 'GDS2', 'defaults': True}
        layout.write(str(temporary))
    layout._destroy()
    emit('Validate completed stream header and end record')
    report['validation']['stream_envelope'] = validate_stream_envelope(temporary)
    report['validation']['native_writer_completed'] = True
    if full_validation:
        emit('Verify layout round trip')
        verify = pya.Layout(False)
        verify.read(str(temporary))
        emit('Validate hierarchical shape counts after readback')
        verify_data = verify.find_layer(1, 0)
        after = {}
        after_counts = {}
        for level in levels:
            top = verify.cell('MASK_L{}'.format(level))
            if top is None or verify_data is None:
                raise JobdeckError('Layout round-trip mask or data layer is missing')
            after[str(level)] = {'bbox_um': box_list(top.dbbox(verify_data)),
                                'hierarchical_shapes': hierarchy_shape_count(top, verify_data, after_counts)}
            if before[str(level)]['hierarchical_shapes'] != after[str(level)]['hierarchical_shapes']:
                raise JobdeckError('Layout round-trip shape count mismatch')
            if any(abs(a-b) > verify.dbu * 1.1 for a, b in zip(before[str(level)]['bbox_um'], after[str(level)]['bbox_um'])):
                raise JobdeckError('Layout round-trip bounding box mismatch')
        report['validation']['after_readback'] = after
        report['validation']['round_trip_passed'] = True
        report['validation']['output_cells'] = verify.cells()
        report['validation']['output_dbu_um'] = verify.dbu
        verify._destroy()
    # Catch inputs modified during conversion without rereading their contents.
    if _file_stamp(job_path) != inspection['jobdeck_stat']:
        raise JobdeckError('Jobdeck changed during conversion: ' + str(job_path))
    for pattern in inspection['patterns']:
        if _file_stamp(pattern['file']) != {key: pattern[key] for key in ('bytes', 'mtime_ns')}:
            raise JobdeckError('Pattern changed during conversion: ' + pattern['file'])
    report['validation']['source_metadata_unchanged'] = True
    report['validation']['source_sha256_computed'] = full_validation
    report['validation']['passed'] = True
    if not full_validation:
        report['validation']['note'] = ('Native source reads, stored-record import checks, placement counts, '
            'bounds and native output completion passed. Full geometry readback and expanded-shape '
            'counts were not performed; the viewer loads the output when it is opened.')
    emit('Publish completed layout')
    published = (publish or _publish_exclusive)(temporary, output_path)
    published = _destination_path(published)
    if (published.parent != output_path.parent or published.suffix.lower() != output_path.suffix.lower()
            or published.is_symlink() or not published.is_file()):
        raise JobdeckError('Publisher returned an invalid output path')
    output_path = published
    report['output'] = str(output_path)
    report['status'] = 'success'
    report['elapsed_seconds'] = round(time.time() - started, 2)
    report['output_bytes'] = output_path.stat().st_size
    report['layers'] = {'1/0': 'Pattern data', '900/0': 'Plate outline, inspection guide only',
        '901/0': 'Declared pattern boundaries, inspection guide only',
        '902/0': 'Approximate title annotations, not writer glyphs'}
    with report_path.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    emit('SUCCESS: {} files, {} placements'.format(len(raw_cache), actual))
    emit(str(output_path))
    return report
