"""Keep appearance and function as independent acceptance criteria across native models."""
import copy
import unittest
from pathlib import Path

from compare_appearance import compare_cards
from local_group import read_json
from native_card import build
from review_optimization import decision, role_changes


VIEWS = ("front", "angle", "back")


class OptimizationReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gate = read_json(Path(__file__).resolve().parents[1] / "assets" / "gate.plan.json")
        gate.pop("budget")
        plaque = gate["parts"][-1]
        plaque["collision"] = False
        cls.gate = build(gate, [])
        split = copy.deepcopy(gate)
        left = split["parts"].pop()
        right = copy.deepcopy(left)
        for sign, piece in ((-1, left), (1, right)):
            piece["position"][0] += sign * piece["scale"][0] / 4
            piece["scale"][0] /= 2
        split["parts"].extend([left, right])
        cls.split = build(split, [])
        cls.merged, _ = compare_cards(cls.split, cls.gate, views=VIEWS, size=256, save_images=False)

    def test_merge_adjacent_decorative_faces(self):
        result = decision(self.split,self.gate,180,160,160,self.merged,VIEWS)
        self.assertEqual(result["decision"],"inspect_key_features",result)
        self.assertEqual(result["saving"],20)

    def test_budget_and_visual_inputs(self):
        for old_cost, cap, visual, reason in (
            (160, 160, self.merged, "no_cost_saving"),
            (180, 150, self.merged, "over_budget"),
            (180, 160, None, "matching_visual_evidence_needed"),
            (180, 160, dict(self.merged,views={"front":{}}), "missing_player_views"),
            (180, 160, dict(self.merged,fully_framed=False), "candidate_not_fully_framed"),
            (180, 160, dict(self.merged,approximation_templates={"candidate":["example"]}),
             "editor_views_needed_for_approximate_mesh"),
        ):
            with self.subTest(reason=reason):
                result=decision(self.split,self.gate,old_cost,160,cap,visual,VIEWS)
                self.assertIn(reason,result["reasons"])
                self.assertEqual(result["decision"],"keep_baseline")

    def test_erasing_visible_plaque(self):
        gate = read_json(Path(__file__).resolve().parents[1] / "assets" / "gate.plan.json")
        gate.pop("budget")
        gate["parts"].pop()
        blank = build(gate, [])
        visual, _ = compare_cards(self.gate,blank,views=VIEWS,size=256,save_images=False)
        result = decision(self.gate,blank,160,140,160,visual,VIEWS)
        self.assertIn("visible_quality_loss_or_unverified_screening", result["reasons"])
        self.assertFalse(result["changed_roles"])

    def test_identical_images_after_removing_collision(self):
        altered = copy.deepcopy(self.gate)
        pillar = altered["component"]["Items"][0]
        node = next(n for n in pillar["Components"] if n["$type"]=="AuCollisionComponent")
        node["bCollisionEnabled"]=False
        visual, _ = compare_cards(self.split,altered,views=VIEWS,size=256,save_images=False)
        self.assertTrue(visual["pass_screening"])
        result = decision(self.split,altered,180,160,160,visual,VIEWS)
        self.assertIn("collision", result["changed_roles"])
        self.assertEqual(result["decision"],"keep_baseline")

    def test_preserve_text_and_orientation(self):
        base = build({"name":"Sign", "parts":[{"name":"Turn","template":"Text",
                      "position":[0,0,1],"scale":[1,1,1],"text":"LEFT"}]},[])
        change = copy.deepcopy(base)
        text_node = next(n for n in change["component"]["Items"][0]["Components"] if n["$type"]=="AuTextMeshComponent")
        text_node["Text"]="RIGHT"
        self.assertIn("text",role_changes(base,change))


if __name__ == "__main__":
    unittest.main()
