"""Check accepted reductions, visible changes, line preservation and hard budgets for layered plans."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from native_preview import BOX
from native_card import build
from simplify_flat_plan import prune


def rectangle(name, x=0, y=0, z=0, color="#CC2211", width=1):
    return {"template":BOX, "name":name, "position":[x,y,z], "scale":[width,.02,1], "color":color}


def reduce(parts, limit=20, keep=(), refit=False, candidate=True):
    return prune({"name":"FlatTest","parts":parts}, {"limit":limit}, keep, 128,refit,return_candidate=candidate)


class FlatPlanTests(unittest.TestCase):
    def test_coplanar_overlap_is_rejected_but_shared_edge_is_allowed(self):
        first = rectangle("red")
        with self.assertRaisesRegex(ValueError,"coplanar parts 'red' and 'blue'"):
            reduce([first,rectangle("blue",x=.25,color="#2233CC")])
        kept, report = reduce([first,rectangle("adjacent",x=1,color="#2233CC")])
        self.assertEqual(len(kept),1)
        self.assertEqual(report["status"],"candidate_only")
        self.assertGreater(report["front_lost_pixels"],0)
        kept, report = reduce([first,rectangle("same color")])
        self.assertEqual(report["front_exact_color_fraction"],1)
        self.assertEqual(report["status"],"accepted")

    def test_silhouette_alone_does_not_measure_color(self):
        parts = [rectangle("pinned red"),rectangle("blue overlay",y=-.03,color="#2233CC")]
        kept, report = reduce(parts,keep=["pinned"],refit=True)
        self.assertEqual(kept,parts[:1])
        self.assertEqual(report["silhouette_iou"],1)
        self.assertEqual(report["front_exact_color_fraction"],0)
        self.assertGreater(report["front_mean_channel_error"],.1)
        self.assertIn("over_25_percent_of_front_subject_pixels_changed_color_or_disappeared",report["review_flags"])
        self.assertEqual(report["status"],"candidate_only")
        self.assertTrue(any(a["changed_pixels"]["angle"]>0 for a in report["native_view_checks"]))

    def test_one_hundred_separate_parts_report_loss(self):
        parts = [rectangle(str(i),2*(i%10),0,2*(i//10)) for i in range(100)]
        kept, report = reduce(parts)
        self.assertEqual(len(kept),1)
        self.assertLess(report["silhouette_iou"],.02)
        self.assertGreater(report["front_mean_channel_error"],.98)
        self.assertIn("lost_over_10_percent_of_front_silhouette",report["review_flags"])

    def test_unoutlined_adjoining_color_patches_can_merge(self):
        parts=[rectangle("left",x=-.5),rectangle("right",x=.5)]
        kept,report=reduce(parts)
        self.assertEqual(report["boxes_merged"],1)
        self.assertEqual(len(kept),1)
        self.assertEqual(kept[0]["color"],parts[0]["color"])
        # The actual renderer must agree in both views, even if only a raster seam differs.
        self.assertEqual(report["status"],"accepted")
        self.assertTrue(all(x["exact_pixels_identical"] for x in report["native_view_checks"]))

    def test_named_outline_keeps_its_color_and_collider_remains(self):
        parts=[rectangle("墨边",width=1.1,color="#16161A"),rectangle("fill",y=-.03,color="#FFD080")]
        kept,report=reduce(parts,refit=True)
        self.assertEqual(report["status"],"candidate_only")
        self.assertEqual(kept,[parts[0]])
        self.assertEqual(report["refitted_colors"],0)
        parts[1]["collision"]=True
        kept,report=reduce(parts)
        self.assertIsNone(kept)
        self.assertEqual(report["status"],"budget_unmet")
        self.assertEqual(report["protected_estimate"],40)

    def test_front_hidden_backing_visible_at_angle_cannot_pass(self):
        parts = [rectangle("backing",y=.28,color="#111133"),rectangle("front",color="#F0F0B0")]
        kept,report = reduce(parts,keep=["front"],candidate=False)
        self.assertIsNone(kept)
        self.assertEqual(report["status"],"candidate_only")
        self.assertEqual(report["silhouette_iou"],1)
        self.assertEqual(report["front_exact_color_fraction"],1)
        self.assertTrue(all(a["changed_pixels"]["front"]==0 and a["changed_pixels"]["angle"]>0
                            for a in report["native_view_checks"]))

    def test_failed_candidate_never_replaces_requested_or_source_plan(self):
        with tempfile.TemporaryDirectory() as scratch:
            folder=Path(scratch)
            original=json.dumps({"name":"input","parts":[rectangle("a"),rectangle("b",x=2)]}).encode()
            source,output,candidate,report=[folder/f"{s}.json" for s in ("source","accepted","candidate","report")]
            source.write_bytes(original)
            command=[sys.executable,"-B",str(Path(__file__).with_name("simplify_flat_plan.py")),str(source),
                     "--limit","20","--name","new","--output",str(output),"--report",str(report),
                     "--candidate-output",str(candidate)]
            attempt=subprocess.run(command,capture_output=True)
            self.assertEqual(attempt.returncode,3,attempt.stderr)
            self.assertFalse(output.exists())
            self.assertEqual(source.read_bytes(),original)
            self.assertEqual(len(json.loads(candidate.read_bytes())["parts"]),1)
            self.assertEqual(json.loads(report.read_bytes())["status"],"candidate_only")

    def test_already_cheap_candidate_must_still_match_approved_card(self):
        older={"name":"approved","parts":[rectangle("ink",width=1.15,color="#16161A"),
                                          rectangle("light",y=-.03,color="#EEF0F2")]}
        simplified={"name":"existing reduced","parts":older["parts"][1:]}
        kept,report=prune(simplified,{"limit":20},[],128,reference_card=build(older,[]))
        self.assertIsNone(kept)
        self.assertEqual(report["appearance_reference"],"approved_native_card")
        self.assertEqual(report["status"],"candidate_only")


if __name__ == "__main__":
    unittest.main()
