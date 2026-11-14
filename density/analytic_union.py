"""Continuous area of overlapping polygon contours inside a rectangular tile.

Coordinates are in GDS database units, including fractional tile boundaries.
KLayout's integer-grid boolean merge can move intersections of oblique edges;
here the union is integrated before rounding any intersection coordinates.
"""
from itertools import groupby
from math import fsum


def _overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class _Node:
    """Bounding-volume tree over raw polygon envelopes in database units."""

    def __init__(self, polygons):
        self.bounds = (min(p[0][0] for p in polygons), min(p[0][1] for p in polygons),
                       max(p[0][2] for p in polygons), max(p[0][3] for p in polygons))
        self.children = ()
        self.polygons = ()
        if len(polygons) <= 12:
            self.polygons = polygons
        else:
            left, bottom, right, top = self.bounds
            axis = int(top - bottom > right - left)
            polygons.sort(key=lambda p: p[0][axis] + p[0][axis + 2])
            mid = len(polygons) // 2
            self.children = (_Node(polygons[:mid]), _Node(polygons[mid:]))

    def query(self, bounds):
        if _overlaps(self.bounds, bounds):
            for record in self.polygons:
                if _overlaps(record[0], bounds):
                    yield record
            for child in self.children:
                yield from child.query(bounds)


class RawUnion:
    """Measure intersecting oblique polygons without a snapped boolean union."""

    def __init__(self, raw, db, bias_dbu=0):
        self.needs_fallback = False
        self.tree = None
        self.rings = {}
        # Edge bias is defined by KLayout's integer-grid sizing operation.
        # Native measure also suffices for a single polygon or Manhattan unions.
        if bias_dbu or raw.size() < 2:
            return
        records, oblique = [], []
        for index, polygon in enumerate(raw.each()):
            b = polygon.bbox()
            record = ((b.left, b.bottom, b.right, b.top), index, polygon)
            records.append(record)
            if not polygon.is_rectilinear():
                oblique.append(record)
        if not oblique:
            return
        tree = _Node(records)
        for bounds, index, _ in oblique:
            if any(other != index for _, other, _ in tree.query(bounds)):
                self.tree = tree
                self.needs_fallback = True
                break

    def area(self, left, bottom, right, top):
        bounds = (left, bottom, right, top)
        contours = []
        for _, index, polygon in self.tree.query(bounds):
            if index not in self.rings:
                rings = [polygon.each_point_hull()]
                rings.extend(polygon.each_point_hole(i) for i in range(polygon.holes()))
                self.rings[index] = [tuple((p.x, p.y) for p in ring) for ring in rings]
            contours.append(self.rings[index])
        return union_area(contours, bounds)


def union_area(contours, bounds):
    """Union area of polygons, each given as [hull, hole, ...] of (x, y) pairs."""
    left, bottom, right, top = bounds
    width, height = right - left, top - bottom
    if width <= 0 or height <= 0:
        return 0.0

    # Translate before doing floating-point arithmetic on small features far
    # from the layout origin. Vertical sides have zero measure in the sweep.
    events = {0.0, width}
    edges = []
    for owner, polygon in enumerate(contours):
        for ring in polygon:
            x1, y1 = ring[-1][0] - left, ring[-1][1] - bottom
            for x, y in ring:
                x2, y2 = x - left, y - bottom
                lo, hi = max(0.0, min(x1, x2)), min(width, max(x1, x2))
                if lo < hi:
                    slope = (y2 - y1) / (x2 - x1)
                    ylo = y1 + slope * (lo - x1)
                    yhi = y1 + slope * (hi - x1)
                    events.update((lo, hi))
                    if slope:
                        for limit in (0.0, height):
                            cut = lo + (limit - ylo) / slope
                            if lo < cut < hi:
                                events.add(cut)
                    edges.append((lo, hi, ylo, slope, owner, min(ylo, yhi), max(ylo, yhi)))
                x1, y1 = x2, y2

    # Only intersections between polygons can change the union's ordering.
    # Compare edges with overlapping x and y spans. Same-polygon contours
    # describe valid GDS regions and do not cross in their interiors.
    edges.sort()
    active = []
    for edge in edges:
        lo, hi, ylo, slope, owner, ymin, ymax = edge
        active = [e for e in active if e[1] > lo]
        for x0, xend, y0, m, other, low, high in active:
            if other == owner or slope == m or ymax < low or ymin > high:
                continue
            cut = lo + (y0 + m * (lo - x0) - ylo) / (slope - m)
            if lo < cut < min(hi, xend):
                events.add(cut)
        active.append(edge)

    # Between two event x positions the union's vertical span is linear.
    # Integrating its midpoint value gives the trapezoid's area exactly.
    positions = sorted(events)
    active, cursor, portions = [], 0, []
    for lo, hi in zip(positions, positions[1:]):
        mid = lo + (hi - lo) / 2
        while cursor < len(edges) and edges[cursor][0] <= lo:
            active.append(edges[cursor])
            cursor += 1
        active = [edge for edge in active if edge[1] > lo]
        crossings = sorted((owner, ylo + slope * (mid - x0))
                           for x0, _, ylo, slope, owner, _, _ in active)
        spans = []
        for _, group in groupby(crossings, key=lambda crossing: crossing[0]):
            ys = (y for _, y in group)
            for lower, upper in zip(ys, ys):
                lower, upper = max(lower, 0.0), min(upper, height)
                if upper > lower:
                    spans.append((lower, upper))
        covered, end = 0.0, 0.0
        for lower, upper in sorted(spans):
            if upper > end:
                covered += upper - max(lower, end)
                end = upper
        portions.append((hi - lo) * covered)
    return fsum(portions)
