import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rules import CHECK_TYPES, LYDrcGenerator, RuleModel, default_report_message


class RuleMessages(unittest.TestCase):
    def test_every_rule_has_an_english_description(self):
        for kind, info in CHECK_TYPES.items():
            with self.subTest(kind=kind):
                params = {f["key"]: f["default"] for f in info["params"]}
                if kind == "bbox_size":
                    params["min_bbox_width"] = 0.15
                rule = RuleModel(check_type=kind, layers=["1/0", "2/0"][:info["layers"]], params=params)
                message = default_report_message(rule)
                self.assertIn("1/0", message)
                self.assertNotRegex(message, r"[\u3400-\u9fff]")
                self.assertIn(".output(", LYDrcGenerator.generate([rule]))

    def test_one_message_for_each_output_and_exact_threshold(self):
        rule = RuleModel(layers=["01/000"], params={"min_width": 0.15876543, "max_width": 2})
        script = LYDrcGenerator.generate([rule])
        self.assertIn('"Width on layer 1/0 < 0.15876543 µm."', script)
        self.assertIn('"Width on layer 1/0 > 2 µm."', script)
        self.assertEqual(default_report_message(rule),
                         "Width on layer 1/0 < 0.15876543 µm. Width on layer 1/0 > 2 µm.")

    def test_angle_reports_failure_of_allowed_bound(self):
        rule = RuleModel(check_type="angle_inner", layers=["2/1"], params={"max_angle": 270},
                         relations={"max_angle": "<"}, angle_range_enabled=True,
                         angle_min=200, angle_max=310)
        self.assertEqual(default_report_message(rule),
                         "Concave interior angle on layer 2/1 >= 270° (checked range 200° to 310°, inclusive).")

    def test_density_and_uncovered_categories(self):
        rule = RuleModel(check_type="density", layers=["4/0"],
                         params={"min_density": 10, "window_size": 50})
        self.assertEqual(default_report_message(rule), "Layer 4/0 density < 10% in a 50 × 50 µm tile.")
        rule = RuleModel(check_type="enclosure", layers=["2/0", "3/0"], params={"min_enclosure": 0.1})
        self.assertIn("Portions of layer 2/0 extend outside enclosing layer 3/0.",
                      LYDrcGenerator.generate([rule]))

    def test_migrate_only_known_legacy_caption_and_preserve_custom(self):
        old = {"check_type": "cd", "rule_name": "WG_width_min", "layers": ["1/0"],
               "params": {"min_width": .16}, "output_msg": "波导宽度不足 — 最小 150nm"}
        rule = RuleModel.from_dict(old)
        self.assertEqual(rule.output_msg, "")
        self.assertIn("< 0.16 µm", default_report_message(rule))
        renamed = dict(old, rule_name="工艺规则")
        self.assertEqual(RuleModel.from_dict(renamed).output_msg, old["output_msg"])
        rule.output_msg = old["output_msg"]
        self.assertEqual(RuleModel.from_dict(rule.to_dict()).output_msg, rule.output_msg)
        self.assertIn(rule.output_msg, LYDrcGenerator.generate([rule]))
