"""Vector illustrations of the geometry measured by each KLayout DRC rule."""
from math import atan2, degrees, hypot

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget


INK = "#24384c"
LINE_A, FILL_A = "#276989", "#d5e9f2"
LINE_B, FILL_B = "#42785d", "#ddecdf"
MEASURE, HIGHLIGHT = "#ad471e", "#f7d7be"
GUIDE, PAPER = "#8595a2", "#fbfcfd"


def _polygon(points):
    return QPolygonF([QPointF(x, y) for x, y in points])


class _Sketch:
    """Coordinates are in a fixed drawing space with a 360 × 132 view box."""

    def __init__(self, painter):
        self.p = painter

    def line(self, x1, y1, x2, y2, color=INK, width=1.5, dashed=False):
        pen = QPen(QColor(color), width, Qt.DashLine if dashed else Qt.SolidLine)
        self.p.setPen(pen)
        self.p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def text(self, x, y, label, color=INK, size=15, bold=False):
        # Scale the geometry independently from text, keeping labels legible
        # in the narrow split view and contained in the card at either size.
        transform = self.p.worldTransform()
        pos = transform.map(QPointF(x, y))
        self.p.save()
        self.p.resetTransform()
        font = QFont(self.p.font())
        font.setPixelSize(round(max(14, min(19, size * transform.m11()))))
        font.setBold(bold)
        self.p.setFont(font)
        self.p.setPen(QColor(color))
        metrics = QFontMetricsF(font, self.p.device())
        width, height = metrics.horizontalAdvance(label) + 4, metrics.height() + 2
        frame = QRectF(self.p.viewport()).adjusted(4, 3, -4, -3)
        left = max(frame.left(), min(pos.x() - width / 2, frame.right() - width))
        top = max(frame.top(), min(pos.y() - height / 2, frame.bottom() - height))
        self.p.drawText(QRectF(left, top, width, height), Qt.AlignCenter, label)
        self.p.restore()

    def poly(self, points, layer="A"):
        stroke, fill = {"A": (LINE_A, FILL_A), "B": (LINE_B, FILL_B),
                        "mark": (MEASURE, HIGHLIGHT)}[layer]
        self.p.setPen(QPen(QColor(stroke), 1.6, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        self.p.setBrush(QColor(fill))
        self.p.drawPolygon(_polygon(points))

    def rect(self, x, y, w, h, layer="A"):
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], layer)

    def outline(self, x, y, w, h):
        self.p.setPen(QPen(QColor(GUIDE), 1.1, Qt.DashLine))
        self.p.setBrush(Qt.NoBrush)
        self.p.drawRect(QRectF(x, y, w, h))

    def hatch(self, box):
        x, y, w, h = box
        self.p.save()
        self.p.setClipRect(QRectF(x, y, w, h), Qt.IntersectClip)
        for i in range(int(x - h), int(x + w) + 8, 7):
            self.line(i, y + h, i + h, y, MEASURE, 1)
        self.p.restore()

    def point(self, x, y):
        self.p.setPen(QPen(QColor(MEASURE), 1.8))
        self.p.setBrush(QColor(PAPER))
        self.p.drawEllipse(QPointF(x, y), 3, 3)

    def leader(self, x, y, elbow, end, label_x, label_y, label):
        self.line(x, y, *elbow, MEASURE, 1.1)
        self.line(*elbow, *end, MEASURE, 1.1)
        self.point(x, y)
        self.text(label_x, label_y, label, MEASURE)

    def arrow(self, a, b, outside=False):
        """Filled arrowheads point to the two measured endpoints."""
        x1, y1 = a
        x2, y2 = b
        length = hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        extension = 13 if outside else 0
        self.line(x1 - extension * ux, y1 - extension * uy,
                  x2 + extension * ux, y2 + extension * uy, MEASURE, 1.25)
        for x, y, direction in [(x1, y1, 1), (x2, y2, -1)]:
            mult = -direction if outside else direction
            bx, by = x + mult * 5.5 * ux, y + mult * 5.5 * uy
            self.p.setPen(Qt.NoPen)
            self.p.setBrush(QColor(MEASURE))
            self.p.drawPolygon(_polygon([(x, y), (bx - 2.2 * uy, by + 2.2 * ux),
                                         (bx + 2.2 * uy, by - 2.2 * ux)]))

    def horizontal(self, left, right, edge_y, y, label):
        overhang = 4 if y > edge_y else -4
        for x in (left, right):
            self.line(x, edge_y, x, y + overhang, GUIDE, 0.9)
        self.arrow((left, y), (right, y), right - left < 22)
        self.text((left + right) / 2, y - 13 if y < edge_y else y + 13, label, MEASURE, 16)

    def vertical(self, top, bottom, edge_x, x, label):
        overhang = 4 if x > edge_x else -4
        for y in (top, bottom):
            self.line(edge_x, y, x + overhang, y, GUIDE, .9)
        self.arrow((x, top), (x, bottom), bottom - top < 22)
        self.text(x + (26 if x > edge_x else -26), (top + bottom) / 2, label, MEASURE, 16)

    def arc(self, x, y, radius, start, sweep):
        self.p.setPen(QPen(QColor(MEASURE), 2))
        self.p.setBrush(Qt.NoBrush)
        self.p.drawArc(QRectF(x - radius, y - radius, 2 * radius, 2 * radius),
                       int(16 * start), int(16 * sweep))


def cd(s):
    s.rect(57, 41, 194, 49)
    s.text(150, 65, "图层 A", LINE_A)
    s.vertical(41, 90, 251, 272, "W")


def gap(s):
    s.rect(56, 33, 89, 64)
    s.rect(213, 33, 90, 64, "B")
    s.text(101, 66, "A", LINE_A)
    s.text(258, 66, "B", LINE_B)
    s.horizontal(145, 213, 33, 21, "间距 d")


def overlap(s):
    s.rect(53, 38, 161, 55)
    s.rect(161, 54, 143, 55, "B")
    s.rect(161, 54, 53, 39, "mark")
    s.hatch((161, 54, 53, 39))
    s.text(105, 66, "A", LINE_A)
    s.text(259, 81, "B", LINE_B)
    s.horizontal(161, 214, 54, 24, "重叠宽度")


def enclosure(s):
    s.rect(59, 24, 229, 85, "B")
    s.rect(105, 46, 141, 42)
    s.text(176, 67, "内层 A", LINE_A)
    s.text(99, 34, "外层 B", LINE_B)
    s.arrow((247, 66), (287, 66))
    s.text(269, 84, "边距", MEASURE)


def area(s):
    pts = [(74,28),(169,28),(169,46),(238,46),(238,95),(164,95),(144,107),(74,107)]
    s.poly(pts)
    s.text(153, 68, "多边形面积 S", LINE_A)


def density(s):
    s.outline(82, 20, 196, 91)
    for x in (93, 138, 183, 228):
        s.rect(x, 25, 18, 81)
    s.text(180, 121, "覆盖率 = 窗内图形面积 / 窗口面积")
    s.text(180, 9, "采样窗口", GUIDE)


def separation(s):
    s.poly([(47,37),(141,37),(141,92),(47,92)])
    s.poly([(216,39),(266,39),(266,57),(310,57),(310,94),(216,94)])
    s.text(96, 65, "A1", LINE_A)
    s.text(251, 73, "A2", LINE_A)
    s.arrow((141,67),(216,67))
    s.text(178, 51, "d", MEASURE)
    s.text(178, 113, "同一层上的两个独立图形")


def notch(s):
    s.poly([(71,25),(150,25),(150,75),(210,75),(210,25),(289,25),(289,106),(71,106)])
    s.arrow((150,50),(210,50))
    s.text(180,35,"缺口",MEASURE)
    s.text(178,91,"同一多边形",LINE_A)


def angle_inner(s):
    s.poly([(61,25),(149,25),(149,57),(259,57),(259,108),(61,108)])
    s.arc(149,57,21,90,270)
    s.text(166,89,"θ = 270°",MEASURE)


def angle_outer(s):
    s.poly([(71,100),(71,37),(241,37),(289,100)])
    s.arc(71,37,25,270,90)
    s.text(131,68,"θ = 90°",MEASURE)


def corner_radius(s):
    s.poly([(56,98),(112,34),(236,34),(282,98)])
    s.arc(112,34,24,-131,131)
    s.text(164,68,"拐角 θ",MEASURE)
    s.text(173,117,"按相邻边的夹角检查")


def inside(s):
    s.rect(50,27,222,79,"B")
    s.rect(75,47,62,37)
    s.rect(237,54,63,31)
    s.text(105,65,"A1",LINE_A)
    s.text(265,69,"A2",LINE_A)
    s.text(67,38,"B",LINE_B)
    s.leader(287,84,(303,98),(314,98),290,112,"未完全包含")


def outside(s):
    s.rect(147,31,144,73,"B")
    s.rect(45,52,61,33)
    s.rect(114,62,68,29)
    s.hatch((147,62,35,29))
    s.text(75,68,"A1",LINE_A)
    s.text(129,75,"A2",LINE_A)
    s.text(241,67,"B",LINE_B)
    s.text(171,116,"交叠的 A2 未完全在 B 外部",MEASURE)


def connected(s):
    s.rect(61,67,143,28)
    s.rect(185,36,42,59,"B")
    s.hatch((185,67,19,28))
    s.rect(267,47,36,36)
    s.text(126,81,"A1",LINE_A)
    s.text(205,51,"B",LINE_B)
    s.text(285,65,"A2",LINE_A)
    s.text(126,112,"接触 / 重叠")
    s.text(284,109,"孤立",MEASURE)


def grid(s):
    for x in range(61,294,23):
        s.line(x,19,x,105,GUIDE,.65,True)
    for y in range(22,105,23):
        s.line(61,y,291,y,GUIDE,.65,True)
    s.poly([(84,45),(153,45),(162,68),(153,91),(84,91)])
    s.leader(162,68,(191,51),(233,51),238,36,"顶点偏离格点")
    s.horizontal(199,222,91,102,"栅距")


def acute_angle(s):
    s.poly([(58,91),(279,43),(225,98)])
    a = degrees(atan2(91 - 43, 279 - 58))
    b = degrees(atan2(98 - 43, 279 - 225))
    s.arc(279,43,49,180+a,b-a)
    s.text(213,69,"θ",MEASURE)
    s.text(161,114,"凸角越尖，θ 越小")


def hole(s):
    outer=QRectF(68,23,181,85)
    inner=QRectF(111,49,82,36)
    path=QPainterPath()
    path.addRect(outer)
    path.addRect(inner)
    path.setFillRule(Qt.OddEvenFill)
    s.p.setPen(QPen(QColor(LINE_A),1.6))
    s.p.setBrush(QColor(FILL_A))
    s.p.drawPath(path)
    s.leader(156,66,(221,39),(263,39),273,24,"孔洞面积")
    s.text(90,96,"A",LINE_A)


def min_edge(s):
    s.poly([(63,34),(206,34),(234,56),(234,96),(63,96)])
    s.line(206,34,234,56,MEASURE,3.0)
    s.leader(220,45,(250,25),(280,25),274,12,"短边 L")


def extension(s):
    s.rect(61,34,156,65,"B")
    s.rect(123,44,132,45)
    s.hatch((217,44,38,45))
    s.text(88,65,"B",LINE_B)
    s.text(161,66,"A",LINE_A)
    s.horizontal(217,255,89,103,"伸出量")


def self_intersect(s):
    s.poly([(76,28),(231,98),(76,98),(231,28)])
    s.leader(153.5,63,(232,64),(274,64),278,50,"边自交")


def bbox_size(s):
    s.poly([(78,83),(116,35),(202,35),(241,69),(219,92),(85,92)])
    s.outline(78,35,163,57)
    s.horizontal(78,241,92,106,"W")
    s.vertical(35,92,241,261,"H")


def non_rectangular(s):
    s.rect(58,37,76,57)
    s.poly([(204,35),(242,35),(242,61),(288,61),(288,92),(204,92)])
    s.text(96,111,"矩形")
    s.text(246,111,"非矩形",MEASURE)


def non_rectilinear(s):
    s.poly([(48,39),(91,39),(91,58),(132,58),(132,93),(48,93)])
    s.poly([(202,38),(251,38),(287,68),(287,93),(202,93)])
    s.line(251,38,287,68,MEASURE,3)
    s.text(91,111,"正交边")
    s.text(249,111,"含斜边",MEASURE)


def proximity(s):
    s.poly([(57,62),(90,27),(150,77),(116,109)])
    s.poly([(193,52),(228,18),(302,73),(272,106)],"B")
    s.text(103,64,"A",LINE_A)
    s.text(247,63,"B",LINE_B)
    s.arrow((150,77),(193,52))
    s.text(171,39,"邻近距离",MEASURE)


_SKETCHES = {fn.__name__: fn for fn in (
    cd, gap, overlap, enclosure, area, density, separation, notch, angle_inner, angle_outer,
    corner_radius, inside, outside, connected, grid, acute_angle, hole, min_edge, extension,
    self_intersect, bbox_size, non_rectangular, non_rectilinear, proximity,
)}


class RuleDiagramWidget(QWidget):
    """Schematic view of a rule type. Repaint vectors at the screen's current pixel ratio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._check_type = None
        self.setMinimumSize(260, 126)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setAccessibleName("DRC 规则测量示意图")

    def sizeHint(self):
        return QSize(420, 164)

    def set_check_type(self, ct):
        if self._check_type != ct:
            self._check_type = ct
            self.setToolTip("")
            self.update()

    def set_rule(self, rule):
        self.set_check_type(rule.check_type if rule else None)
        layers = getattr(rule, "layers", [])
        mapping = "　".join(f"图层 {symbol} = {value}"
                           for symbol, value in zip("AB", layers) if value)
        self.setToolTip(mapping)
        self.setAccessibleDescription(mapping)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        box = QRectF(self.rect()).adjusted(.7, .7, -.7, -.7)
        p.setPen(QPen(QColor("#d6dfe6"), 1))
        p.setBrush(QColor(PAPER))
        p.drawRoundedRect(box, 6, 6)
        draw = _SKETCHES.get(self._check_type)
        if draw:
            scale = min((box.width() - 10) / 326, (box.height() - 6) / 132)
            p.translate((self.width()-360*scale)/2, (self.height()-132*scale)/2)
            p.scale(scale,scale)
            draw(_Sketch(p))
        p.end()
