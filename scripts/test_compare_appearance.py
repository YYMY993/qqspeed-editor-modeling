"""Tests for fixed-camera comparison, masked colors, local feature loss and false additions."""
import copy
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from compare_appearance import compare_cards, compare_registered
from local_group import read_json
from native_card import build


class AppearanceCheck(unittest.TestCase):
    def test_native_building_keeps_all_three_cameras_and_handles_clipping(self):
        plan=read_json(Path(__file__).resolve().parents[1]/"assets/gate.plan.json")
        base=build(plan,[])
        views=("front","angle","back")
        before,_=compare_cards(base,base,size=160,views=views,save_images=False)
        self.assertTrue(before["pass_screening"] and before["fully_framed"] and before["exact_pixels_identical"])
        self.assertTrue(all(before["views"][v]["changed_pixel_count"]==0 for v in views))
        shifted=copy.deepcopy(plan)
        extra=copy.deepcopy(shifted["parts"][0])
        extra.update(name="outside",position=[100,0,1])
        shifted["parts"].append(extra)
        shifted.pop("budget",None)
        added=build(shifted,[])
        result,_=compare_cards(base,added,size=160,views=("front",),save_images=False)
        self.assertTrue(result["exact_pixels_identical"])
        self.assertFalse(result["fully_framed"])
        self.assertFalse(result["pass_screening"])

    def test_enclosed_primitive_can_be_removed_without_visible_change(self):
        outer={"name":"外壳","template":"UGC_Base_001","position":[0,0,0],"scale":[3,2,4],"color":"#becba7"}
        inner=dict(outer,name="封闭内芯",scale=[.4,.3,.5],color="#372939")
        base=build({"name":"双件","parts":[outer,inner]},[])
        candidate=build({"name":"单件","parts":[outer]},[])
        result,_=compare_cards(base,candidate,size=176,views=("front","angle","back"),save_images=False)
        self.assertTrue(result["fully_framed"] and result["exact_pixels_identical"] and result["pass_screening"])

    def test_mask_excludes_background_and_external_shadow_and_retains_gray_body(self):
        a=Image.new("RGB",(144,112),"#111111")
        b=Image.new("RGB",a.size,"#eeeeee")
        position=(37,31,104,77)
        for image in (a,b):
            ImageDraw.Draw(image).rectangle(position,fill="#e8e8e1")
        mask=Image.new("L",a.size)
        ImageDraw.Draw(mask).rectangle(position,fill=255)
        report,_=compare_registered(a,b,masks=(mask,mask),save_images=False)
        stats=report["views"]["registered"]["global"]
        self.assertTrue(report["exact_pixels_identical"] and report["pass_screening"])
        self.assertEqual(stats["subject_pixels"],68*47)
        self.assertIsNone(stats["outer_dark"]["recall"])
        with self.assertRaisesRegex(ValueError,"subject mask"):
            compare_registered(a,b)
        changed=mask.copy()
        ImageDraw.Draw(changed).rectangle((61,38,75,50),fill=0)
        report,_=compare_registered(a,b,masks=(mask,changed),save_images=False)
        self.assertLess(report["views"]["registered"]["global"]["silhouette_iou"],1)

    def test_changed_color_edges_and_inner_outer_ink(self):
        source=Image.new("RGBA",(144,112))
        ImageDraw.Draw(source).rectangle((28,20,115,95),fill="#f6de99",outline="black",width=3)
        clean=source.copy()
        ImageDraw.Draw(source).line((60,48,89,48),fill="#242535",width=4)
        region={"registered":{"detail":[.35,.31,.69,.60]}}
        report,images=compare_registered(source,clean,regions=region)
        stats=report["views"]["registered"]["named_regions"][0]
        self.assertFalse(report["pass_screening"])
        self.assertEqual(stats["inner_dark"]["recall"],0)
        self.assertLess(stats["color_edges"]["recall"],1)
        self.assertEqual(len(images),2)
        revers,_=compare_registered(clean,source,save_images=False)
        self.assertGreater(revers["views"]["registered"]["global"]["inner_dark"]["added_pixels"],0)
        lighter=source.copy()
        ImageDraw.Draw(lighter).rectangle((28,20,115,95),outline="#f6de99",width=3)
        report,_=compare_registered(source,lighter,save_images=False)
        stats=report["views"]["registered"]["global"]
        self.assertGreater(stats["outer_dark"]["missing_pixels"],0)
        self.assertEqual(stats["silhouette_iou"],1)
        self.assertEqual(stats["inner_dark"]["recall"],1)

    def test_unknown_geometry_fails_and_unknown_region_fails(self):
        plan=read_json(Path(__file__).resolve().parents[1]/"assets/gate.plan.json")
        baseline=build(plan,[])
        unknown=copy.deepcopy(baseline)
        unknown["spawn"]["Items"][0]["$template"]="UGC_Unknown"
        with self.assertRaisesRegex(ValueError,"offline geometry"):
            compare_cards(baseline,unknown,size=100)
        with self.assertRaisesRegex(ValueError,"outside this comparison"):
            compare_cards(baseline,baseline,views=("front",),regions={"back":{"door":[0,0,1,1]}})


if __name__=="__main__":
    unittest.main()
