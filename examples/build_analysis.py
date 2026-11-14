"""Rebuild the two annotated GDS examples and their case manifests (klayout.db only)."""
from pathlib import Path
import json

import klayout.db as db


DBU = 0.001  # GDS coordinates are integer nanometres.
OUT = Path(__file__).resolve().parent


def units(value):
    return round(value / DBU)


class Atlas:
    """One top cell with a translated child cell for each independently selectable case."""

    def __init__(self, kind):
        self.kind = kind
        self.layout = db.Layout()
        self.layout.dbu = DBU
        self.top = self.layout.create_cell(kind.upper() + "_EXAMPLES")
        self.cases = []

    def new(self, slug, name, size, layers, expected, reference, *, base=None, tile=None, bias=0):
        index = len(self.cases)
        ident = f"{self.kind[0].upper()}{index + 1:02d}"
        # Four columns, row 1 at the top when the file is opened in KLayout.
        x, y = 15 * (index % 4), -16 * (index // 4)
        w, h = size
        case = {"id": ident, "name": name, "layers": [[layer, 0] for layer in layers],
                "bbox": [x, y, x + w, y + h], "bias": bias}
        if base is not None:
            case["base_layers"] = [[layer, 0] for layer in base]
        if tile is not None:
            case["tile"] = list(tile)
        case.update(expected=expected, reference=reference)
        self.cases.append(case)
        self.cell = self.layout.create_cell(ident + "_" + slug)
        self.top.insert(db.CellInstArray(self.cell.cell_index(), db.Trans(units(x), units(y))))
        # Draw the analysis boundary and its caption on separate, unselected layers.
        corners = [(0, 0), (w, 0), (w, h), (0, h), (0, 0)]
        frame = db.Path([db.Point(units(a), units(b)) for a, b in corners], 12)
        self.cell.shapes(self.layout.layer(250, 0)).insert(frame)
        text = db.Text(ident + " " + slug.replace("_", " "), db.Trans(0, units(h + 0.35)))
        text.size = units(0.55)
        self.cell.shapes(self.layout.layer(251, 0)).insert(text)

    def rect(self, layer, x0, y0, x1, y1):
        box = db.Box(*map(units, (x0, y0, x1, y1)))
        self.cell.shapes(self.layout.layer(layer, 0)).insert(box)

    def polygon(self, layer, vertices):
        poly = db.Polygon([db.Point(units(x), units(y)) for x, y in vertices])
        self.cell.shapes(self.layout.layer(layer, 0)).insert(poly)

    def rails(self, layer, width_nm, count=5, pitch_nm=200, height_nm=1000):
        # A real hierarchical array exercises recursive shape collection.
        rail = self.layout.create_cell("RAIL_" + str(width_nm) + "NM")
        rail.shapes(self.layout.layer(layer, 0)).insert(db.Box(0, 0, width_nm, height_nm))
        self.cell.insert(db.CellInstArray(rail.cell_index(), db.Trans(),
                                         db.Vector(pitch_nm, 0), db.Vector(0, height_nm), count, 1))

    def save(self):
        options = db.SaveLayoutOptions()
        options.gds2_write_timestamps = False
        self.layout.write(str(OUT / (self.kind + ".gds")), options)
        manifest = {"units": "µm", "top": self.top.name, "cases": self.cases}
        (OUT / (self.kind + ".json")).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def density_examples():
    atlas = Atlas("density")

    def case(slug, name, coverage, expected, *, size=(10, 10), tile=(2, 2), layers=(1,), bias=0):
        atlas.new(slug, name, size, layers, expected, {"coverage_pct": coverage}, tile=tile, bias=bias)

    case("FULL", "全覆盖窗口", 100, "每个 2 × 2 µm 窗口均被填满，各窗口及总覆盖率均为 100%。")
    atlas.rect(1, 0, 0, 10, 10)
    case("EMPTY", "空窗口与图层选择", 0, "范围内只有 2/0 图形；选择 1/0 时，覆盖率为 0%。")
    atlas.rect(2, 1, 1, 9, 9)
    case("QUADRANT", "局部方块", 25, "角落方块占 5 × 5 / (10 × 10) = 25%；四个窗口中一个为 100%。", tile=(5, 5))
    atlas.rect(1, 0, 0, 5, 5)
    case("SAME_UNION", "同层重叠去重", 60, "两块各 6 × 4 µm，重叠 3 × 4 µm。并集 36 µm²，占 10 × 6 µm 的 60%。", size=(10, 6))
    atlas.rect(1, 0, 1, 6, 5)
    atlas.rect(1, 3, 1, 9, 5)
    case("CROSS_UNION", "跨层交叠并集", 64, "两层横、竖条各占 40 µm²，交叠 16 µm²；(40 + 40 − 16) / 100 = 64%。", layers=(1, 2))
    atlas.rect(1, 0, 3, 10, 7)
    atlas.rect(2, 3, 0, 7, 10)
    case("GROW", "正偏置扩边", 36, "4 × 4 µm 方块四边各向外 1 µm；6² / 10² = 36%。", bias=1)
    atlas.rect(1, 3, 3, 7, 7)
    case("SHRINK", "负偏置缩边", 4, "4 × 4 µm 方块四边各向内 1 µm；2² / 10² = 4%。", bias=-1)
    atlas.rect(1, 3, 3, 7, 7)
    case("EDGE_TILE", "边缘不足一个窗口", 100 / 9, "最后一列仅宽 1 µm 且全满。三列密度为 0%、0%、100%；总覆盖率为 1/9 ≈ 11.1111%。",
         size=(9, 6), tile=(4, 3))
    atlas.rect(1, 8, 0, 9, 6)
    case("RAIL_50", "50 nm 层级光栅", 25, "5 根 50 nm 线条，周期 200 nm；每个完整周期的密度为 50/200 = 25%。",
         size=(1, 1), tile=(.2, .25))
    atlas.rails(1, 50)
    case("RAIL_10", "10 nm 细线", 5, "200 nm 周期内含 10 nm 线，真实面积占比为 5%，无需按像素取样。",
         size=(1, 1), tile=(.2, .25))
    atlas.rails(1, 10)
    case("DIAGONAL", "斜边切过窗口", 50, "直角三角形面积 10 × 10 / 2 = 50 µm²。四个窗口自下向上分别为 100%、50% 和 50%、0%。", tile=(5, 5))
    atlas.polygon(1, [(0, 0), (10, 0), (0, 10)])
    case("RING", "带孔图形", 64, "外框 10 × 10 µm，中心孔 6 × 6 µm；(100 − 36) / 100 = 64%。")
    for rect in [(0, 0, 10, 2), (0, 8, 10, 10), (0, 2, 2, 8), (8, 2, 10, 8)]:
        atlas.rect(1, *rect)
    atlas.save()


def area_examples():
    atlas = Atlas("area")

    def case(slug, name, target, base, expected, *, size=(10, 10), layers=(1,), bases=(10,), bias=0):
        reference = {"target_um2": target, "base_um2": base,
                     "ratio_pct": 100 * target / base if base else None}
        atlas.new(slug, name, size, layers, expected, reference, base=bases, bias=bias)

    case("QUARTER", "单层面积比", 25, 100, "目标面积 5² = 25 µm²，基准面积 10² = 100 µm²，占比 25%。")
    atlas.rect(1, 2, 2, 7, 7)
    atlas.rect(10, 0, 0, 10, 10)
    case("DISJOINT", "多层目标合并", 30, 100, "两个不重叠目标分别为 3 × 5 µm 和 5 × 3 µm，占比 (15 + 15) / 100 = 30%。", layers=(1, 2))
    atlas.rect(1, 0, 0, 3, 5)
    atlas.rect(2, 5, 6, 10, 9)
    atlas.rect(10, 0, 0, 10, 10)
    case("BOTH_UNIONS", "目标与基准均跨层交叠", 36, 80, "目标并集 24 + 24 − 12 = 36 µm²；基准并集 60 + 60 − 40 = 80 µm²，占比 45%。",
         layers=(1, 2), bases=(10, 11))
    atlas.rect(1, 0, 2, 6, 6)
    atlas.rect(2, 3, 2, 9, 6)
    atlas.rect(10, 0, 0, 10, 6)
    atlas.rect(11, 0, 2, 10, 8)
    case("SAME_UNION", "同层重叠面积去重", 28, 64, "目标两块各 4²，共用 2²；(16 + 16 − 4) / 64 = 43.75%。")
    atlas.rect(1, 1, 1, 5, 5)
    atlas.rect(1, 3, 3, 7, 7)
    atlas.rect(10, 0, 0, 8, 8)
    case("GROW_BOTH", "两组图层同施正偏置", 24, 48, "单边 +1 µm 后，目标从 2 × 4 变为 4 × 6，基准从 4 × 6 变为 6 × 8，占比 50%。", bias=1)
    atlas.rect(1, 3, 3, 5, 7)
    atlas.rect(10, 2, 2, 6, 8)
    case("ZERO_BASE", "基准为空", 4, 0, "目标面积为 4 µm²，基准面积为零，占比无定义，界面显示 n/a。")
    atlas.rect(1, 3, 3, 5, 5)
    case("OVER_100", "目标面积超过基准", 36, 16, "目标 6² = 36 µm²，基准 4² = 16 µm²，面积比为 225%。")
    atlas.rect(1, 1, 1, 7, 7)
    atlas.rect(10, 2, 2, 6, 6)
    case("FINE_LINE", "10 nm 线阵列", .05, 1, "五根 0.01 × 1 µm 细线，总面积 0.05 µm²；基准为 1 µm²，占比 5%。", size=(1, 1))
    atlas.rails(1, 10)
    atlas.rect(10, 0, 0, 1, 1)
    atlas.save()


if __name__ == "__main__":
    density_examples()
    area_examples()
