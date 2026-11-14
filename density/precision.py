"""Continuous rectangular tile areas of integer-DBU KLayout polygons."""
import math

from .analytic_union import RawUnion, union_area


def axis_edges(start, stop, step):
    if not all(math.isfinite(v) for v in (start, stop, step)) or not start < stop or step <= 0:
        raise ValueError("Calculation bounds and tile dimensions must be positive and finite")
    count = max(1, math.ceil((stop - start) / step - 1e-9))
    return [start + i * step for i in range(count)] + [stop]


def load_raw(db, layout, cell, layers, bounds, dbu, bias):
    # KLayout sizes polygons on the database grid. Its default miter mode can
    # extend diagonal corners beyond a one-bias bounding box.
    halo = 2 * abs(bias) + 1
    left, bottom, right, top = (v / dbu for v in bounds)
    box = db.Box(math.floor(left) - halo, math.floor(bottom) - halo,
                 math.ceil(right) + halo, math.ceil(top) + halo)
    raw = db.Region()
    for layer, datatype in sorted(set(map(tuple, layers))):
        li = layout.find_layer(layer, datatype)
        if li is not None:
            raw.insert(cell.begin_shapes_rec_touching(li, box))
    return raw


def _integer_runs(edges):
    """Group uniform runs on the DBU grid; partial end tiles form a second run."""
    rounded = [round(v) for v in edges]
    if any(abs(a - b) > max(1e-12, 2 * math.ulp(a)) for a, b in zip(edges, rounded)):
        return []
    runs = []
    for i, (low, high) in enumerate(zip(rounded, rounded[1:])):
        step = high - low
        if step <= 0:
            return []
        if runs and step == runs[-1][2]:
            runs[-1][1] += 1
        else:
            runs.append([i, 1, step, low])
    return runs


class PreparedGeometry:
    """Prepared layout union with queries expressed in (possibly fractional) DBUs."""

    def __init__(self, raw, bias_dbu=0):
        try:
            import pya as db
        except ImportError:
            import klayout.db as db
        self.db = db
        self.union = RawUnion(raw, db, bias_dbu)
        self.region = None if self.union.needs_fallback else raw.merged()
        if bias_dbu:
            self.region = self.region.sized(bias_dbu).merged()
        self._index = None

    def area(self, left, bottom, right, top):
        """Area inside a continuous box in square DBUs."""
        if self.union.needs_fallback:
            return self.union.area(left, bottom, right, top)
        if self._index is None:
            self._index = self.db.Shapes()
            for poly in self.region.each():
                self._index.insert(poly.bbox() if poly.is_box() else poly)
        query = self.db.Box(math.floor(left), math.floor(bottom),
                            math.ceil(right), math.ceil(top))
        portions = []
        for shape in self._index.each_overlapping(query):
            box = shape.bbox()
            if shape.is_box():
                dx = max(0.0, min(right, box.right) - max(left, box.left))
                dy = max(0.0, min(top, box.top) - max(bottom, box.bottom))
                portions.append(dx * dy)
                continue
            polygon = shape.polygon
            if left <= box.left and right >= box.right and bottom <= box.bottom and top >= box.top:
                portions.append(polygon.area2() * 0.5)
                continue
            rings = [polygon.each_point_hull()]
            rings.extend(polygon.each_point_hole(i) for i in range(polygon.holes()))
            contours = [tuple((p.x, p.y) for p in ring) for ring in rings]
            portions.append(union_area([contours], (left, bottom, right, top)))
        return math.fsum(portions)

    def tile_rows(self, x, y, progress=None, cancelled=None):
        """Return coverage fractions and total area for this tile grid."""
        nx, ny = len(x) - 1, len(y) - 1
        xruns, yruns = _integer_runs(x), _integer_runs(y)
        rows = [[0.0] * nx for _ in range(ny)]
        row_areas = []
        if self.region is not None and xruns and yruns:
            # Native rasterize analytically integrates the polygon edges into
            # double areas. Bound temporary buffers and retain cancellation.
            for first_y, nrows, dy, origin_y in yruns:
                for offset in range(0, nrows, 32):
                    if cancelled and cancelled():
                        raise RuntimeError("cancelled")
                    count = min(32, nrows - offset)
                    for first_x, ncols, dx, origin_x in xruns:
                        areas = self.region.rasterize(self.db.Point(origin_x, origin_y + dy * offset),
                                                     self.db.Vector(dx, dy), ncols, count)
                        for index, row in enumerate(areas):
                            row_areas.append(math.fsum(row))
                            rows[first_y + offset + index][first_x:first_x + ncols] = [
                                max(0.0, min(1.0, v / (dx * dy))) for v in row]
                    if progress:
                        progress((first_y + offset + count) / ny)
        else:
            for i, (bottom, top) in enumerate(zip(y, y[1:])):
                if cancelled and cancelled():
                    raise RuntimeError("cancelled")
                portions = []
                for j, (left, right) in enumerate(zip(x, x[1:])):
                    a = self.area(left, bottom, right, top)
                    portions.append(a)
                    rows[i][j] = max(0.0, min(1.0, a / ((right-left) * (top-bottom))))
                row_areas.append(math.fsum(portions))
                if progress:
                    progress((i + 1) / ny)
        return rows, math.fsum(row_areas)


def worker_result(db, spec):
    layout = db.Layout()
    layout.read(spec["path"])
    cell = layout.cell(spec["cellname"]) if spec.get("cellname") else layout.top_cell()
    if cell is None:
        raise ValueError("Worker cannot find the selected cell")
    dbu = layout.dbu
    x0, y0, x1, y1 = spec["bbox"]
    xe = axis_edges(x0, x1, spec["tile_w"])
    r0, r1 = spec["row0"], spec["row1"]
    ye = axis_edges(y0, y1, spec["tile_h"])[r0:r1 + 1]
    bias = round(spec["bias_um"] / dbu)
    x, y = [v / dbu for v in xe], [v / dbu for v in ye]

    def group(layers):
        raw = load_raw(db, layout, cell, layers, (x0, ye[0], x1, ye[-1]), dbu, bias)
        return PreparedGeometry(raw, bias).tile_rows(x, y)

    if "layers" in spec:
        rows, _ = group(spec["layers"])
        return {"row0": r0, "row1": r1, "data": rows}
    target, ta = group(spec["target_layers"])
    if sorted(spec["target_layers"]) == sorted(spec["base_layers"]):
        base, ba = target, ta
    else:
        base, ba = group(spec["base_layers"])
    return {"row0": r0, "row1": r1, "dbu": dbu, "target": target, "base": base,
            "target_area_dbu2": ta, "base_area_dbu2": ba}

def run_worker_files(spec_path, result_path):
    """Run one predefined density/area job with the available geometry backend."""
    import base64
    import json
    import pickle
    import traceback
    try:
        try:
            import pya as db
        except ImportError:
            import klayout.db as db
        with open(spec_path, encoding="utf8") as stream:
            result = worker_result(db, json.load(stream))
        message = "OK\n" + base64.b64encode(pickle.dumps(result)).decode("ascii")
        status = 0
    except Exception:
        message = "ERR\n" + traceback.format_exc()
        status = 1
    with open(result_path, "w", encoding="utf8") as stream:
        stream.write(message)
    return status
