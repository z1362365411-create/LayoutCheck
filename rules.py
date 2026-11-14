"""Rule definitions and Ruby DRC deck generation shared by both editors."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Optional

CHECK_TYPES = {
    "cd": {
        "name": "CD — 线宽检查",
        "desc": "检查单一图层的线宽是否满足最小/最大约束",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_width", "label": "最小线宽", "unit": "μm", "default": 0.15},
            {"key": "max_width", "label": "最大线宽", "unit": "μm", "default": None},
        ],
        "icon": "",
    },
    "gap": {
        "name": "Gap — 间距检查",
        "desc": "检查两个图层之间的间距是否满足最小约束",
        "layers": 2,
        "layer_labels": ["图层 A", "图层 B"],
        "params": [
            {"key": "min_gap", "label": "最小间距", "unit": "μm", "default": 0.20},
        ],
        "icon": "",
    },
    "overlap": {
        "name": "Overlap — 重叠检查",
        "desc": "检查两个图层重叠区域是否满足最小/最大约束",
        "layers": 2,
        "layer_labels": ["图层 A", "图层 B"],
        "params": [
            {"key": "min_overlap", "label": "最小重叠", "unit": "μm", "default": 0.05},
            {"key": "max_overlap", "label": "最大重叠", "unit": "μm", "default": None},
        ],
        "icon": "",
    },
    "enclosure": {
        "name": "Enclosure — 包围检查",
        "desc": "检查外层图层包围内层图层的边距是否满足约束",
        "layers": 2,
        "layer_labels": ["内层图层", "外层图层"],
        "params": [
            {"key": "min_enclosure", "label": "最小包围边距", "unit": "μm", "default": 0.10},
        ],
        "icon": "",
    },
    "area": {
        "name": "Area — 面积检查",
        "desc": "检查图形面积是否满足最小/最大约束",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_area", "label": "最小面积", "unit": "μm²", "default": 0.50},
            {"key": "max_area", "label": "最大面积", "unit": "μm²", "default": None},
        ],
        "icon": "",
    },
    "density": {
        "name": "Density — 密度检查",
        "desc": "检查图层在指定窗口内的密度是否满足范围",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_density", "label": "最小密度", "unit": "%", "default": 10},
            {"key": "max_density", "label": "最大密度", "unit": "%", "default": 90},
            {"key": "window_size", "label": "窗口大小", "unit": "μm", "default": 100},
        ],
        "icon": "",
    },
    "separation": {
        "name": "Separation — 分离检查",
        "desc": "检查同一图层内部图形之间的最小分离距离",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_separation", "label": "最小分离距离", "unit": "μm", "default": 0.20},
        ],
        "icon": "",
    },
    "notch": {
        "name": "Notch — 缺口检查",
        "desc": "检查图形边缘缺口的尺寸是否超出限制",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_notch", "label": "最小缺口", "unit": "μm", "default": 0.10},
            {"key": "max_notch", "label": "最大缺口", "unit": "μm", "default": None},
        ],
        "icon": "",
    },
    "angle_inner": {
        "name": "Angle Inner — 内角检查",
        "desc": "检查几何图形内角（凹角）的角度是否满足范围",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_angle", "label": "最小内角", "unit": "°", "default": 90},
            {"key": "max_angle", "label": "最大内角", "unit": "°", "default": 270},
        ],
        "icon": "",
    },
    "angle_outer": {
        "name": "Angle Outer — 外角检查",
        "desc": "检查几何图形外角（凸角）的角度是否满足范围",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_angle", "label": "最小外角", "unit": "°", "default": 90},
            {"key": "max_angle", "label": "最大外角", "unit": "°", "default": 270},
        ],
        "icon": "",
    },
    "corner_radius": {
        "name": "Corner Radius — 拐角角度检查",
        "desc": "检查几何图形拐角处的角度是否满足约束（越尖锐的角有效拐弯半径越小）",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_radius", "label": "最小拐角角度", "unit": "°", "default": 90.0},
            {"key": "max_radius", "label": "最大拐角角度", "unit": "°", "default": None},
        ],
        "icon": "",
    },
    "inside": {
        "name": "Inside — 包含检查",
        "desc": "检查图层A的所有图形是否完全在图层B内部",
        "layers": 2,
        "layer_labels": ["图层 A (内)", "图层 B (外)"],
        "params": [],
        "icon": "",
    },
    "outside": {
        "name": "Outside — 外部检查",
        "desc": "检查图层A的所有图形是否完全在图层B外部",
        "layers": 2,
        "layer_labels": ["图层 A", "图层 B"],
        "params": [],
        "icon": "",
    },
    "connected": {
        "name": "Connected — 连通性检查",
        "desc": "标记图层 A 中未与图层 B 接触或重叠的图形",
        "layers": 2,
        "layer_labels": ["图层 A", "图层 B"],
        "params": [],
        "icon": "",
    },
    "grid": {
        "name": "Grid — 格点对齐检查",
        "desc": "检查图形是否对齐到制造格点，防止因格点偏差导致的工艺误差",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "grid_size", "label": "格点大小", "unit": "μm", "default": 0.01},
        ],
        "icon": "",
    },
    "acute_angle": {
        "name": "Acute Angle — 锐角检查",
        "desc": "检查是否存在过于尖锐的角（可能导致光损耗或工艺缺陷）",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "max_acute_angle", "label": "最大锐角", "unit": "°", "default": 45},
        ],
        "icon": "",
    },
    "hole": {
        "name": "Hole — 孔洞检查",
        "desc": "检查图形内部是否存在不需要的孔洞或空隙",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_hole_area", "label": "最小孔洞面积", "unit": "μm²", "default": 0.01},
            {"key": "max_hole_area", "label": "最大孔洞面积", "unit": "μm²", "default": None},
        ],
        "icon": "",
    },
    "min_edge": {
        "name": "Min Edge — 最小边长检查",
        "desc": "检查多边形最小边长，防止过短的边造成光刻工艺困难",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_edge_length", "label": "最小边长", "unit": "μm", "default": 0.05},
        ],
        "icon": "",
    },
    "extension": {
        "name": "Extension — 延伸检查",
        "desc": "检查图层A是否过度延伸到图层B之外（如金属覆盖通孔的区域）",
        "layers": 2,
        "layer_labels": ["图层 A (被包裹)", "图层 B (包裹层)"],
        "params": [
            {"key": "min_extension", "label": "最小延伸量", "unit": "μm", "default": 0.05},
            {"key": "max_extension", "label": "最大延伸量", "unit": "μm", "default": None},
        ],
        "icon": "",
    },
    "self_intersect": {
        "name": "Self-Intersect — 自交检查",
        "desc": "检测是否存在自相交的多边形（拓扑错误）",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [],
        "icon": "",
    },
    "bbox_size": {
        "name": "BBox Size — 边界框检查",
        "desc": "检查图形外接矩形（Bounding Box）的宽度/高度是否满足约束",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [
            {"key": "min_bbox_width", "label": "最小 BBox 宽度", "unit": "μm", "default": None},
            {"key": "max_bbox_width", "label": "最大 BBox 宽度", "unit": "μm", "default": None},
            {"key": "min_bbox_height", "label": "最小 BBox 高度", "unit": "μm", "default": None},
            {"key": "max_bbox_height", "label": "最大 BBox 高度", "unit": "μm", "default": None},
        ],
        "icon": "",
    },
    "non_rectangular": {
        "name": "Non-Rectangular — 非矩形检查",
        "desc": "检查是否存在非矩形的图形（某些工艺层要求所有图形为矩形）",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [],
        "icon": "",
    },
    "non_rectilinear": {
        "name": "Non-Rectilinear — 非正交检查",
        "desc": "检查是否存在非正交（非 Manhattan）的图形，如斜线或曲线",
        "layers": 1,
        "layer_labels": ["目标图层"],
        "params": [],
        "icon": "",
    },
    "proximity": {
        "name": "Proximity — 邻近检查",
        "desc": "检查两个图层之间是否过于靠近（类似 Gap 但属于警告级别）",
        "layers": 2,
        "layer_labels": ["图层 A", "图层 B"],
        "params": [
            {"key": "min_distance", "label": "最小距离", "unit": "μm", "default": 1.0},
        ],
        "icon": "",
    },
}

RELATIONS = ["<", "<=", ">", ">=", "==", "!="]

# Previous editors saved these example captions as if the user had entered
# them. Match the original rule name, type and complete caption on import.
_EXAMPLE_CAPTIONS = {
    ("cd", "WG_width_min"): {"波导宽度不足 — 最小 150nm"},
    ("gap", "WG_spacing"): {"波导间距不足 — 最小 200nm"},
    ("overlap", "Via_overlap"): {"金属-通孔重叠不足"},
    ("enclosure", "SiN_enclosure"): {"SiN 被 Si 包围不足"},
    ("angle_inner", "WG_bend_inner_angle"): {"波导内角超出范围 90°~180°", "波导凹角超出范围 180°~270°"},
    ("angle_outer", "WG_bend_outer_angle"): {"波导外角超出范围 180°~270°", "波导凸角超出范围 90°~180°"},
    ("corner_radius", "WG_corner_angle"): {"波导拐角角度过小 — 最小 90°"},
    ("grid", "Grid_10nm"): {"图形未对齐到 10nm 格点"},
    ("acute_angle", "No_sharp_corners"): {"存在锐角 (<45°) 拐角"},
    ("self_intersect", "No_self_intersection"): {"检测到自相交多边形"},
    ("non_rectilinear", "Manhattan_only"): {"检测到非正交 (非 Manhattan) 图形"},
}


# ═══════════════════════════════════════════════════════════
#  DATA MODEL
# ═══════════════════════════════════════════════════════════

@dataclass
class RuleModel:
    check_type: str = "cd"
    rule_name: str = ""
    enabled: bool = True
    layers: list = field(default_factory=list)
    params: dict = field(default_factory=dict)
    relations: dict = field(default_factory=dict)
    angle_range_enabled: bool = False
    angle_min: Optional[float] = None
    angle_max: Optional[float] = None
    output_msg: str = ""

    def to_dict(self):
        return {
            "check_type": self.check_type,
            "rule_name": self.rule_name,
            "enabled": self.enabled,
            "layers": self.layers,
            "params": self.params,
            "relations": self.relations,
            "angle_range_enabled": self.angle_range_enabled,
            "angle_min": self.angle_min,
            "angle_max": self.angle_max,
            "output_msg": self.output_msg,
            "output_msg_mode": "custom" if self.output_msg else "auto",
        }

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict):
            raise ValueError("规则配置需要 JSON 对象")
        layers = d.get("layers", [])
        params = d.get("params", {})
        relations = d.get("relations", {})
        if not isinstance(layers, list) or not isinstance(params, dict) or not isinstance(relations, dict):
            raise ValueError("规则的 layers、params 或 relations 字段格式有误")
        check_type = d.get("check_type", "cd")
        if not isinstance(check_type, str) or check_type not in CHECK_TYPES:
            raise ValueError(f"未知规则类型 {check_type!r}")
        name = str(d.get("rule_name") or "")
        message = str(d.get("output_msg") or "")
        if "output_msg_mode" not in d and message in _EXAMPLE_CAPTIONS.get((check_type, name), ()):
            message = ""
        return cls(
            check_type=check_type,
            rule_name=name,
            enabled=d.get("enabled", True),
            layers=[str(layer) for layer in layers],
            params=params.copy(),
            relations=relations.copy(),
            angle_range_enabled=d.get("angle_range_enabled", False),
            angle_min=d.get("angle_min"),
            angle_max=d.get("angle_max"),
            output_msg=message,
        )


def default_relation(key, ct):
    if ct in ("angle_inner", "angle_outer"):
        return ">=" if key == "min_angle" else "<="
    if key == "max_acute_angle":
        return "<"
    return ">" if key.startswith("max_") else "<"


def available_relations(ct, key):
    return [] if key in ("grid_size", "window_size") else RELATIONS.copy()


def _ruby_string(value):
    # JSON and Ruby double quotes share the basic escapes. Ruby additionally
    # interpolates #{...}, #$var and #@var in a double-quoted string.
    return json.dumps(str(value), ensure_ascii=False).replace("#", r"\#")


def _number(value, name, maximum=None):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}需要填写数值") from None
    if not math.isfinite(result) or result < 0 or (maximum is not None and result > maximum):
        raise ValueError(f"{name}超出范围")
    return result


def _layer(value):
    match = re.fullmatch(r"\s*([0-9]{1,5})\s*(?:/\s*([0-9]{1,5}))?\s*", str(value))
    if not match:
        raise ValueError(f"图层 {value!r} 格式有误，应为层号/数据类型，例如 1/0")
    result = tuple(int(part or 0) for part in match.groups())
    if max(result) > 65535:
        raise ValueError(f"图层 {value!r} 超出 GDS 范围")
    return result


_OPPOSITE = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "==": "!=", "!=": "=="}


def _display_layer(rule, index):
    if len(rule.layers) <= index or not str(rule.layers[index]).strip():
        return "?"
    value = rule.layers[index]
    try:
        layer, datatype = _layer(value)
        return f"{layer}/{datatype}"
    except ValueError:
        # The live editor may ask for a preview midway through typing a layer.
        return str(value).strip()


def _display_number(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return str(value or "?")
    return str(parsed).removesuffix(".0")


def _condition_message(rule, key):
    a, b = _display_layer(rule, 0), _display_layer(rule, 1)
    ct = rule.check_type
    if key == "uncovered":
        return f"Portions of layer {a} extend outside enclosing layer {b}."
    statements = {
        "inside": f"Shapes on layer {a} are not fully inside layer {b}.",
        "outside": f"Shapes on layer {a} are not fully outside layer {b}.",
        "connected": f"Shapes on layer {a} neither touch nor overlap layer {b}.",
        "self_intersect": f"Self-overlapping or non-orientable polygons on layer {a}.",
        "non_rectangular": f"Non-rectangular shapes on layer {a}.",
        "non_rectilinear": f"Shapes with non-Manhattan edges on layer {a}.",
        "hole": f"Holes in shapes on layer {a}.",
        "extension": f"Shapes on layer {a} extend outside layer {b}.",
    }
    if not key:
        return statements.get(ct, "")
    value = _display_number(rule.params.get(key))
    relation = rule.relations.get(key, default_relation(key, ct))
    if ct == "grid":
        return f"Vertices on layer {a} are off the {value} µm grid."
    if ct == "density":
        window = _display_number(rule.params.get("window_size", 100))
        return f"Layer {a} density {relation} {value}% in a {window} × {window} µm tile."
    if ct in ("angle_inner", "angle_outer"):
        kind = "Concave" if ct == "angle_inner" else "Convex"
        message = f"{kind} interior angle on layer {a} {_OPPOSITE.get(relation, '?')} {value}°"
        if rule.angle_range_enabled:
            low = _display_number(0 if rule.angle_min is None else rule.angle_min)
            high = _display_number(360 if rule.angle_max is None else rule.angle_max)
            message += f" (checked range {low}° to {high}°, inclusive)"
        return message + "."
    names = {
        "cd": f"Width on layer {a}",
        "gap": f"Spacing on layer {a}" if a == b else f"Spacing between layers {a} and {b}",
        "overlap": f"Overlap of layers {a} and {b}",
        "enclosure": f"Enclosure of layer {a} by layer {b}",
        "area": f"Polygon area on layer {a}",
        "separation": f"Spacing between distinct polygons on layer {a}",
        "notch": f"Notch width on layer {a}",
        "corner_radius": f"Interior corner angle on layer {a}",
        "acute_angle": f"Convex interior angle on layer {a}",
        "hole": f"Hole area on layer {a}",
        "min_edge": f"Edge length on layer {a}",
        "extension": f"Width of layer {a} geometry outside layer {b}",
        "bbox_size": f"Bounding-box {'width' if key.endswith('width') else 'height'} on layer {a}",
        "proximity": f"Spacing on layer {a}" if a == b else f"Spacing between layers {a} and {b}",
    }
    unit = " µm²" if ct in ("area", "hole") else "°" if ct in ("acute_angle", "corner_radius") else " µm"
    return f"{names[ct]} {relation} {value}{unit}."


def default_report_message(rule):
    """Human-readable automatic marker text, also available while editing."""
    info = CHECK_TYPES.get(rule.check_type)
    if info is None:
        return ""
    keys = [p["key"] for p in info["params"]
            if p["key"] != "window_size" and rule.params.get(p["key"]) not in ("", None)]
    if rule.check_type == "enclosure" and any(
            rule.relations.get(k, default_relation(k, "enclosure")) in ("<", "<=") for k in keys):
        keys.append("uncovered")
    if not keys and rule.check_type not in ("hole", "extension") and info["params"]:
        return "Enter a threshold to generate the report message."
    return " ".join(_condition_message(rule, key) for key in (keys or [""]))


def _angle_check(rule, layer, relation, value):
    # KLayout measures signed changes in edge direction; the editor measures
    # the interior polygon angle (180 degrees + signed turn).
    bounds = rule.check_type in ("angle_inner", "angle_outer")
    if bounds:
        relation = _OPPOSITE[relation]
    direction = ">" if rule.check_type == "angle_inner" else "<"
    terms = [f"{layer}.drc(corners {relation} {value - 180.0})"]
    if bounds or rule.check_type == "acute_angle":
        terms.append(f"{layer}.drc(corners {direction} 0.0)")
    if bounds and rule.angle_range_enabled:
        low = _number(0 if rule.angle_min is None else rule.angle_min, "角度下限", 360)
        high = _number(360 if rule.angle_max is None else rule.angle_max, "角度上限", 360)
        if low > high:
            raise ValueError("角度范围的下限超过上限")
        terms.extend([f"{layer}.drc(corners >= {low - 180.0})", f"{layer}.drc(corners <= {high - 180.0})"])
    return "(" + " & ".join(terms) + ")"


def _density_check(layer, relation, value, window):
    # The density engine uses closed intervals, including both endpoints.
    # Use the complementary selector for strict upper/lower comparisons.
    fraction = repr(value / 100.0)
    intervals = {"<": (fraction, "nil"), "<=": ("nil", fraction),
                 ">": ("nil", fraction), ">=": (fraction, "nil"),
                 "==": (fraction, fraction), "!=": (fraction, fraction)}
    lower, upper = intervals[relation]
    method = "without_density" if relation in ("!=", "<", ">") else "with_density"
    return f"{layer}.{method}({lower}, {upper}, tile_size({window}.um))"


def _rule_checks(rule, layers):
    """Yield (Ruby expression, category suffix) for each active condition."""
    ct = rule.check_type
    a = "layer_a"
    b = "layer_b"
    binary_tests = {
        "inside": f"{a}.not_inside({b})",
        "outside": f"{a}.not_outside({b})",
        "connected": f"{a}.not_interacting({b})",
        "non_rectangular": f"{a}.non_rectangles",
        "non_rectilinear": f"{a}.non_rectilinear",
        "self_intersect": f"{a}.raw.odd_polygons",
    }
    if ct in binary_tests:
        yield binary_tests[ct], ""
        return
    outputs = 0
    for param in CHECK_TYPES[ct]["params"]:
        key = param["key"]
        raw = rule.params.get(key)
        if raw is None or raw == "" or key == "window_size":
            continue
        value = _number(raw, param["label"], {"%": 100, "°": 360}.get(param["unit"]))
        relation = rule.relations.get(key, default_relation(key, ct))
        if relation not in RELATIONS:
            raise ValueError(f"{param['label']}关系符无效")
        if ct == "grid":
            if value == 0:
                raise ValueError("格点大小必须大于 0")
            expression = f"{a}.ongrid({value}.um)"
        elif ct == "density":
            window = _number(rule.params.get("window_size", 100), "窗口大小")
            if window == 0:
                raise ValueError("窗口大小必须大于 0")
            expression = _density_check(a, relation, value, window)
        elif ct in ("angle_inner", "angle_outer", "acute_angle", "corner_radius"):
            expression = _angle_check(rule, a, relation, value)
        else:
            target, metric = _metric(ct, key, layers)
            # A Float is in micrometres (or square micrometres for area).
            expression = f"{target}.drc({metric} {relation} {value})"
        yield expression, key
        outputs += 1
        if ct == "enclosure" and relation in ("<", "<="):
            # The edge-distance check alone misses a wholly uncovered island.
            yield f"({a} - {b})", "uncovered"
    if outputs == 0:
        if ct == "hole":
            yield f"{a}.holes", ""
        elif ct == "extension":
            yield f"{a}.not_inside({b})", ""
        else:
            raise ValueError("请至少填写一项检查阈值")


def _metric(ct, key, layers):
    if ct in ("gap", "proximity"):
        return "layer_a", "space" if layers[0] == layers[1] else "separation(layer_b)"
    if ct == "bbox_size":
        return "layer_a", "bbox_width" if key.endswith("width") else "bbox_height"
    metrics = {
        "cd": ("layer_a", "width"),
        "overlap": ("layer_a", "overlap(layer_b)"),
        "enclosure": ("layer_b", "enclosing(layer_a)"),
        "area": ("layer_a", "area"),
        "separation": ("layer_a", "isolated"),
        "notch": ("layer_a", "notch"),
        "hole": ("layer_a.holes", "area"),
        "min_edge": ("layer_a", "primary.edges.length"),
        "extension": ("(layer_a - layer_b)", "width"),
    }
    return metrics[ct]


class LYDrcGenerator:
    @staticmethod
    def generate(rules: list[RuleModel]) -> str:
        lines = []
        for index, rule in enumerate(rules, 1):
            if not rule.enabled:
                continue
            label = str(rule.rule_name or f"rule_{index:03d}")
            try:
                if rule.check_type not in CHECK_TYPES:
                    raise ValueError(f"未知规则类型 {rule.check_type!r}")
                info = CHECK_TYPES[rule.check_type]
                if len(rule.layers) != info["layers"]:
                    raise ValueError(f"需要 {info['layers']} 个图层")
                layers = [_layer(value) for value in rule.layers]
                lines.append(f"# Rule {index} - {' '.join(label.splitlines())}")
                for var, (number, datatype) in zip(("layer_a", "layer_b"), layers):
                    lines.append(f"{var} = input({number}, {datatype})")
                for expression, key in _rule_checks(rule, layers):
                    description = _ruby_string(rule.output_msg or _condition_message(rule, key))
                    category = _ruby_string(f"{label} ({key})" if key else label)
                    lines.append(f"{expression}.output({category}, {description})")
                lines.append("")
            except (TypeError, ValueError) as error:
                raise ValueError(f"第 {index} 项规则「{label}」：{error}") from None
        if not lines:
            raise ValueError("请至少启用一项 DRC 规则")
        return "\n".join(lines)
