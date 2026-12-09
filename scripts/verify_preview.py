"""Offline regressions for hierarchy, reflections, local mesh frames and native curve donors."""
import copy
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

from native_card import build
from native_preview import geometry, mesh
from shape_support import BOX, DROP, HEMISPHERE, QUARTER_SHELL, ROUND_RINGS


def card(*codes):
    parts = [{"template": code, "name": code, "position": [0,0,0], "scale": [1,1,1]} for code in codes]
    return build({"name": "PreviewTest", "parts": parts}, [])


class PreviewTests(unittest.TestCase):
    def test_mesh_frame_before_nonuniform_item_frame(self):
        doc = card(BOX)
        s, obj = doc["spawn"]["Items"][0], doc["component"]["Items"][0]
        # An offset and quarter-turn do not commute with the nonuniform parent scale.
        s["Transform"].update(Position=[10,20,30], Scale=[2,3,4])
        root = next(n for n in obj["Components"] if n["$type"] == "AuSceneComponent")
        root["LocalTransform"] = copy.deepcopy(s["Transform"])
        node = next(n for n in obj["Components"] if n["$type"] == "AuMeshComponent")
        node["LocalTransform"] = {"Position":[1,-2,.5], "Rotation":[math.sqrt(.5),0,0,math.sqrt(.5)],
                                  "Scale":[3,2,.05]}
        vertices = mesh(BOX)
        expected = np.stack([-2*vertices[:,:,1], 3*vertices[:,:,0], .05*vertices[:,:,2]], axis=-1)
        expected = (expected + [1,-2,.5])*[2,3,4]+[10,20,30]
        np.testing.assert_allclose(geometry(doc,None)[0], expected, atol=1e-12)
        node["LocalTransform"]["Rotation"] = [1,1,0,0]
        with self.assertRaisesRegex(ValueError, "rotation"):
            geometry(doc,None)

    def test_hidden_subtree_and_mirror(self):
        doc = card(BOX, DROP)
        items, objects = doc["spawn"]["Items"], doc["component"]["Items"]
        with self.assertRaisesRegex(ValueError,"No verified offline geometry"):
            geometry(doc,None)
        items[1]["MirrorMask"] = 1
        with self.assertRaisesRegex(ValueError, "MirrorMask"):
            geometry(doc,None,approximate_shapes=True)
        group, node = copy.deepcopy(items[-1]), copy.deepcopy(objects[-1])
        uid = max(n["$uid"] for o in objects for n in o["Components"])+4
        group.update({"$uid":uid, "Active":False, "Children":[items[1]["$uid"]]})
        node["$uid"], node["Components"][0]["$uid"], node["RootComponent"]["$ref"] = uid,uid+1,uid+1
        items[-1]["Children"] = [items[0]["$uid"],uid]
        items.append(group)
        objects.append(node)
        marks = set()
        np.testing.assert_allclose(geometry(doc,None,approximation_ids=marks)[0],mesh(BOX))
        geometry(doc,None,approximate_shapes=True,approximation_ids=marks)
        self.assertEqual(marks,set())
        items[0]["MirrorMask"] = 2
        with self.assertRaisesRegex(ValueError, "MirrorMask"):
            geometry(doc,None)

    def test_four_quarter_walls_form_a_thin_open_ellipse(self):
        unit_card = card(QUARTER_SHELL)
        with self.assertRaisesRegex(ValueError, "No verified offline geometry"):
            geometry(unit_card, None)
        parts = []
        for i, (x, y) in enumerate(((1.5,.5),(-1.5,.5),(-1.5,-.5),(1.5,-.5))):
            a = i*math.pi/4
            parts.append({"template": QUARTER_SHELL, "name": f"quarter {i}",
                          "position": [x,y,0], "scale": [6,2,.08] if i%2==0 else [2,6,.08],
                          "rotation": [math.cos(a),0,0,math.sin(a)]})
        marks = set()
        doc = json.loads(json.dumps(build({"name":"Ellipse", "parts":parts}, [])))
        faces, _ = geometry(doc,None,approximate_shapes=True,approximation_ids=marks)
        points = faces.reshape(-1,3)
        np.testing.assert_allclose(points.min(0),[-3,-1,-.04],atol=1e-9)
        np.testing.assert_allclose(points.max(0),[3,1,.04],atol=1e-9)
        radii = np.linalg.norm(points[:,:2]/[3,1],axis=1)
        np.testing.assert_allclose([radii.min(),radii.max()],[.935,1.0],atol=1e-9)
        self.assertEqual(marks,{QUARTER_SHELL})
        # The two cap faces of adjacent quadrants meet at each of the four axes.
        quadrants = faces.reshape(4,-1,3)
        for i, boundary in enumerate(((0,1),(-3,0),(0,-1),(3,0))):
            for sector in (quadrants[i],quadrants[(i+1)%4]):
                self.assertLess(np.min(np.linalg.norm(sector[:,:2]-boundary,axis=1)),1e-8)

    def test_curves_from_bundled_donors(self):
        sizes = {HEMISPHERE:[1,1,.5], DROP:[.492,.492,1.128],
                 "UGC_Base_031":[1.4,1.4,.2], "UGC_Base_032":[1.4,.7,.2], "UGC_Base_033":[.7,.7,.2]}
        for code, dimensions in sizes.items():
            with self.subTest(code=code):
                doc = card(code)
                with self.assertRaisesRegex(ValueError, "No verified offline geometry"):
                    geometry(doc,None)
                points = geometry(doc,None,approximate_shapes=True)[0].reshape(-1,3)
                np.testing.assert_allclose(points.max(0)-points.min(0),dimensions,atol=1e-9)
                if code == HEMISPHERE:
                    self.assertGreater(np.ptp(points[np.isclose(points[:,2],.25),0]),.99)
                    self.assertLess(np.ptp(points[np.isclose(points[:,2],-.25),0]),.01)
                if code == DROP:
                    self.assertLess(np.ptp(points[points[:,2]>.42,0]),np.ptp(points[points[:,2]<-.2,0]))
                if code in ROUND_RINGS:
                    # Arc centre in its centred bounding box; an open tube must not close across its hole.
                    centre = {"UGC_Base_031":[0,0], "UGC_Base_032":[0,-.35], "UGC_Base_033":[-.35,-.35]}[code]
                    radii = np.linalg.norm(points[:,:2]-centre,axis=1)
                    self.assertGreater(radii.min(),.49)
                    self.assertLess(radii.max(),.71)
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp)/"curves.json",Path(tmp)/"curves.png"
            source.write_text(json.dumps(card(*sizes)),encoding="utf-8")
            subprocess.run([sys.executable,"-B",str(Path(__file__).with_name("native_preview.py")),str(source),
                            "--size","180","--approximate-shapes","--output",str(output)],check=True,capture_output=True)
            with Image.open(output) as im:
                self.assertEqual(set(im.info["ApproximateTemplates"].split()),set(sizes))


if __name__ == "__main__":
    unittest.main()
