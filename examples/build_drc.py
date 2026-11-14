"""Rebuild the self-contained LayoutCheck Ruby DRC example. Requires klayout.db."""
import json
from pathlib import Path

import klayout.db as db


HERE = Path(__file__).resolve().parent
DBU = 0.001
PITCH_X, PITCH_Y = 20, 9
TEXT_LAYER = 250


class Board:
    def __init__(self):
        self.layout = db.Layout()
        self.layout.dbu = DBU
        self.top = self.layout.create_cell("LAYOUTCHECK_DRC")
        self.rules = []
        self.cases = []

    def add(self, kind, expected, params=None, *, relations=None, suffix="", two=False,
            same=False, angle_range=None):
        i = len(self.rules) + 1
        n = f"{i:02d}_{kind}{suffix}"
        self.cell = self.layout.create_cell(n.upper())
        x, y = ((i-1) % 4) * PITCH_X, -((i-1) // 4) * PITCH_Y
        self.top.insert(db.CellInstArray(self.cell.cell_index(), db.Trans(round(x/DBU), round(y/DBU))))
        self.layers = [10 + 2*i, 11 + 2*i]
        pair = [self.layers[0], self.layers[0] if same else self.layers[1]]
        rule = dict(check_type=kind, rule_name=n, enabled=True,
                    layers=[f"{v}/0" for v in (pair if two else pair[:1])],
                    params=params or {}, relations=relations or {}, output_msg="")
        if angle_range:
            rule.update(angle_range_enabled=True, angle_min=angle_range[0], angle_max=angle_range[1])
        self.rules.append(rule)
        self.cases.append(dict(rule_name=n, check_type=kind, cell=self.cell.name, origin_um=[x,y],
                               pass_from_local_x_um=9.5, expected=expected))
        self.label(n.replace("_"," ").upper(), 0, 5.6, 1.15)
        self.label("FAIL", 0, 4.5, .8)
        self.label("PASS", 10, 4.5, .8)
        return self

    def label(self, text, x, y, magnification):
        shapes = db.TextGenerator.default_generator().text(text, DBU, magnification)
        shapes.move(round(x/DBU), round(y/DBU))
        self.cell.shapes(self.layout.layer(TEXT_LAYER, 0)).insert(shapes)

    def rect(self, x, y, w, h, layer=0):
        box = db.DBox(x,y,x+w,y+h)
        self.cell.shapes(self.layout.layer(self.layers[layer],0)).insert(box)

    def polygon(self, xy, layer=0):
        poly = db.Polygon([db.Point(round(x/DBU),round(y/DBU)) for x,y in xy])
        self.cell.shapes(self.layout.layer(self.layers[layer],0)).insert(poly)

    def ring(self, x, size):
        poly = db.DPolygon(db.DBox(x,0,x+3,3))
        poly.insert_hole(db.DBox(x+.3,.3,x+.3+size,.3+size))
        self.cell.shapes(self.layout.layer(self.layers[0],0)).insert(poly)

    def spacing(self, cross=False):
        for x, gap in [(0,.1),(10,.5)]:
            self.rect(x,0,1,1)
            self.rect(x+1+gap,0,1,1,1 if cross else 0)

    def triangle_control(self):
        self.polygon([(0,0),(2,0),(.25,1)])
        self.rect(10,0,1,1)

    def notch(self, x, w):
        self.polygon([(x,0),(x+2+w,0),(x+2+w,3),(x+1+w,3),
                      (x+1+w,1),(x+1,1),(x+1,3),(x,3)])

    def save(self):
        opts = db.SaveLayoutOptions()
        opts.gds2_write_timestamps = False
        self.layout.write(str(HERE/"drc.gds"), opts)
        (HERE/"drc.json").write_text(json.dumps(
            dict(version="2.0", rules=self.rules, cases=self.cases),
            ensure_ascii=False, indent=2)+"\n",encoding="utf-8")


def build():
    b = Board()
    b.add("cd","线宽下限 0.20 µm。左侧线宽 0.10 µm，右侧 0.40 µm。",dict(min_width=.2))
    b.rect(0,0,.1,2); b.rect(10,0,.4,2)
    b.add("gap","同层间距下限 0.20 µm。左侧 0.10 µm，右侧 0.50 µm。",dict(min_gap=.2),two=True,same=True)
    b.spacing()
    b.add("gap","跨层间距下限 0.20 µm。左侧 0.10 µm，右侧 0.50 µm。",dict(min_gap=.2),two=True,suffix="_cross")
    b.spacing(cross=True)
    b.add("overlap","重叠下限 0.20 µm。左侧搭接 0.10 µm，右侧 0.50 µm。",dict(min_overlap=.2),two=True)
    for x, overlap in [(0,.1),(10,.5)]:
        b.rect(x,0,2,1); b.rect(x+2-overlap,-.5,2,2,1)
    b.add("enclosure","左侧内层方块的四边包围量仅 0.10 µm，另一方块完全未被覆盖。右侧包围量 0.50 µm。",
          dict(min_enclosure=.2),two=True)
    for x, margin in [(0,.1),(10,.5)]:
        b.rect(x,0,1,1); b.rect(x-margin,-margin,1+2*margin,1+2*margin,1)
    b.rect(4,0,1,1)
    b.add("area","面积允许 0.50～2.00 µm²。左侧两个图形分别为 0.25 和 4.00 µm²，右侧为 1.00 µm²。",dict(min_area=.5,max_area=2))
    b.rect(0,0,.5,.5); b.rect(4,0,2,2); b.rect(10,0,1,1)
    b.add("density","四个 4 × 4 µm 窗口依次为 10%、90%、50%、50%。前两个窗口分别越过 25% 和 75% 限值。",
          dict(min_density=25,max_density=75,window_size=4))
    # Align the bounding box exactly to all four windows; the last half tile
    # touches its rightmost edge so KLayout centers the grid at the intended origin.
    for x,w in [(0,.4),(4,3.6),(8,2),(14,2)]: b.rect(x,0,w,4)
    b.add("separation","独立多边形间距下限 0.20 µm。左侧间距 0.10 µm，右侧 0.50 µm。",dict(min_separation=.2))
    b.spacing()
    b.add("notch","U 形缺口下限 0.25 µm。左侧缺口 0.10 µm，右侧 0.60 µm。",dict(min_notch=.25))
    b.notch(0,.1); b.notch(10,.6)
    b.add("angle_inner","检查 190°～330° 的凹角，允许 240°～300°。左侧有 315° 和 225° 凹角，右侧为 270°。",
          dict(min_angle=240,max_angle=300),angle_range=(190,330))
    # A triangular cutout from the top gives a 315-degree re-entrant corner.
    b.polygon([(0,0),(4,0),(4,3),(3,3),(1,1),(1,3),(0,3)])
    b.polygon([(5,0),(9,0),(9,3),(8,3),(7,2),(6,2),(5,3)])
    b.notch(10,.7)
    b.add("angle_outer","凸角允许 60°～120°。左侧包含小于 60° 的尖角与 135° 倒角；右侧方块为 90°。",
          dict(min_angle=60,max_angle=120),angle_range=(0,180))
    b.triangle_control()
    b.polygon([(4,0),(6,0),(6,1),(5,2),(4,2)])
    b.add("corner_radius","拐角以角度衡量。左侧有小于 60° 的顶角，右侧方块为 90°。",
          dict(min_radius=60))
    b.triangle_control()
    b.add("inside","左侧 A 部分伸出 B；右侧 A 完全在 B 内。",two=True)
    b.rect(0,0,2,1); b.rect(.5,-.5,2,2,1)
    b.rect(10,0,1,1); b.rect(9.7,-.3,1.6,1.6,1)
    b.add("outside","左侧 A 与 B 部分重叠；右侧两个图形分离。",two=True)
    b.rect(0,0,2,1); b.rect(1,0,2,1,1)
    b.rect(10,0,1,1); b.rect(12,0,1,1,1)
    b.add("connected","左侧 A 与 B 分离；右侧沿一条边接触即满足连接条件。",two=True)
    b.rect(0,0,1,1); b.rect(2,0,1,1,1)
    b.rect(10,0,1,1); b.rect(11,0,1,1,1)
    b.add("grid","网格间距为 10 nm。左侧四个顶点沿 X 偏离 5 nm，右侧顶点全部在格点上。",dict(grid_size=.01))
    b.rect(.005,0,1,1); b.rect(10,0,1,1)
    b.add("acute_angle","左侧三角形的尖角小于 45°；右侧方块为 90°。",dict(max_acute_angle=45))
    b.triangle_control()
    b.add("hole","孔面积允许 0.10～1.00 µm²。左侧孔为 0.04 和 1.44 µm²，右侧孔为 0.36 µm²。",dict(min_hole_area=.1,max_hole_area=1))
    for x,w in [(0,.2),(4,1.2),(10,.6)]: b.ring(x,w)
    b.add("min_edge","左侧斜切边长 50 nm，小于 100 nm 下限；右侧边长 1 µm。",dict(min_edge_length=.1))
    b.polygon([(0,0),(1,0),(1,.97),(.96,1),(0,1)])
    b.rect(10,0,1,1)
    b.add("extension","检查 A 超出 B 部分的线宽。左侧 0.10 µm，小于 0.25 µm 下限；右侧 0.50 µm。",dict(min_extension=.25),two=True)
    for x, extension in [(0,.1),(10,.5)]:
        b.rect(x,0,2,1); b.rect(x-1,-1,3-extension,3,1)
    b.add("self_intersect","左侧蝴蝶结形边界故意自交；右侧矩形边界简单闭合。")
    b.polygon([(0,0),(2,2),(0,2),(2,0)])
    b.rect(10,0,2,2)
    b.add("bbox_size","包围盒宽高均允许 0.50～2 µm。左侧两个包围盒为 0.20 × 3 和 3 × 0.20 µm；右侧为 1 × 1 µm。",
          dict(min_bbox_width=.5,max_bbox_width=2,min_bbox_height=.5,max_bbox_height=2))
    b.rect(0,0,.2,3); b.rect(4,0,3,.2); b.rect(10,0,1,1)
    b.add("non_rectangular","左侧 L 形虽然正交但不是矩形；右侧为矩形。")
    b.polygon([(0,0),(2,0),(2,1),(1,1),(1,2),(0,2)]); b.rect(10,0,1,1)
    b.add("non_rectilinear","左侧三角形具有斜边；右侧方形边均平行坐标轴。")
    b.triangle_control()
    b.add("proximity","跨层邻近限值 0.20 µm。左侧间距 0.10 µm；右侧 0.50 µm。",dict(min_distance=.2),two=True)
    b.spacing(cross=True)
    b.add("hole","无面积阈值时标出所有孔。左侧有一个孔，右侧为实心方块。",suffix="_any")
    b.ring(0,.6); b.rect(10,0,3,3)
    b.add("extension","无延伸量阈值时检查 A 是否超出 B。左侧部分外伸；右侧全部被覆盖。",
          suffix="_any",two=True)
    b.rect(0,0,2,1); b.rect(.5,-.5,2,2,1)
    b.rect(10,0,1,1); b.rect(9.7,-.3,1.6,1.6,1)
    b.add("area","等于 1.00 µm² 才标记。左侧正好等于该值，右侧为 1.50 µm²。", dict(min_area=1),
          relations={"min_area":"=="}, suffix="_equal")
    b.rect(0,0,1,1); b.rect(10,0,1.5,1)
    b.add("cd","宽度允许 0.50～2 µm。左侧方块边长 0.25 和 3 µm；右侧边长 1 µm。",
          dict(min_width=.5,max_width=2),suffix="_bounds")
    b.rect(0,0,.25,.25); b.rect(4,0,3,3); b.rect(10,0,1,1)
    b.add("area","面积不等于 1.00 µm² 即标记。左侧 0.50 µm²，右侧恰等于 1.00 µm²。",
          dict(min_area=1),relations={"min_area":"!="},suffix="_unequal")
    b.rect(0,0,.5,1); b.rect(10,0,1,1)
    b.add("area","面积小于或等于 0.50 µm² 即标记，包含左侧恰等于边界的图形。右侧为 1.00 µm²。",
          dict(min_area=.5),relations={"min_area":"<="},suffix="_inclusive")
    b.rect(0,0,.5,1); b.rect(10,0,1,1)
    b.add("bbox_size","包围盒宽度大于或等于 2 µm 即标记。左侧恰等于 2 µm，右侧宽 1 µm。",
          dict(max_bbox_width=2),relations={"max_bbox_width":">="},suffix="_inclusive")
    b.rect(0,0,2,1); b.rect(10,0,1,1)
    b.save()


if __name__ == "__main__":
    build()
