"""Offline regression checks for the transparent 2D primitive planner."""

import unittest
from collections import Counter
from io import BytesIO

import numpy as np
from mask_plan import make_plan
from native_card import build
from native_preview import geometry
from PIL import Image, ImageDraw
from shape_budget import budget_report
from shape_support import BOX, CYLINDER, PRISM


def plan(image, **options):
    data = BytesIO()
    image.save(data, "PNG")
    data.seek(0)
    return make_plan(
        data, "mixed test", options.pop("height", 59), options.pop("colors", 6), 59, 0.2, **options
    )


class MixedShapesTests(unittest.TestCase):
    def test_one_piece_canonical_faces(self):
        for name, code in (("ellipse", CYLINDER), ("triangle", PRISM)):
            with self.subTest(name=name):
                im = Image.new("RGBA", (71, 65))
                d = ImageDraw.Draw(im)
                if name == "ellipse":
                    d.ellipse((3, 3, 67, 61), fill="blue")
                else:
                    d.polygon([(3, 61), (35, 3), (67, 61)], fill="blue")
                old = plan(im, mode="boxes")
                new = plan(im, budget=20)
                self.assertGreater(len(old["parts"]), 25)
                self.assertEqual([p["template"] for p in new["parts"]], [code])
                world, _ = geometry(build(new, []), None)
                extent = np.ptp(world.reshape(-1, 3), axis=0)
                self.assertAlmostEqual(extent[1], 0.2, places=5)
                self.assertGreater(extent[0], 60)
                self.assertGreater(extent[2], 56)
                if code == PRISM:
                    top = world.reshape(-1, 3)
                    xs = top[top[:, 2] > 57, 0]
                    self.assertTrue(len(xs) > 0 and np.ptp(xs) < 1)

    def test_hole_gap_and_face_mark(self):
        im = Image.new("RGBA", (42, 28))
        d = ImageDraw.Draw(im)
        d.rectangle((1, 1, 22, 26), fill="bisque")
        d.rectangle((7, 9, 14, 20), fill=(0, 0, 0, 0))
        d.rectangle((25, 1, 40, 26), fill="bisque")
        d.rectangle((27, 6, 28, 7), fill="black")
        result = plan(im, height=26, budget=180, protect_boxes=[(24, 1, 14, 13)])
        self.assertLessEqual(len(result["parts"]), 9)
        # Independent front-view hit test on the exported triangles checks both negative space and ink.
        world, colors = geometry(build(result, []), None)
        xyz = world[:, :, ::2]

        def colors_at(x, y):
            point = np.array([(x + 0.5 - 21) * 59 / 26, (27 - y - 0.5) * 59 / 26])
            edges = np.roll(xyz, -1, axis=1) - xyz
            offset = point - xyz
            cp = edges[:, :, 0] * offset[:, :, 1] - edges[:, :, 1] * offset[:, :, 0]
            # Ignore edge-on side walls.
            area = (xyz[:, 1, 0] - xyz[:, 0, 0]) * (xyz[:, 2, 1] - xyz[:, 0, 1]) - (
                xyz[:, 1, 1] - xyz[:, 0, 1]
            ) * (xyz[:, 2, 0] - xyz[:, 0, 0])
            hit = ((cp >= -1e-7).all(1) | (cp <= 1e-7).all(1)) & (abs(area) > 1e-7)
            return colors[hit]

        self.assertFalse(len(colors_at(10, 15)))
        self.assertFalse(len(colors_at(23, 9)))
        self.assertTrue(np.any((colors_at(27, 6) == 0).all(1)))
        self.assertTrue(budget_report(result["parts"], result["budget"])["within_limit"])

    def test_rotated_ellipse_and_beam(self):
        for code in (CYLINDER, BOX):
            im = Image.new("RGBA", (101, 101))
            d = ImageDraw.Draw(im)
            if code == CYLINDER:
                d.ellipse((17, 32, 83, 68), fill="red")
            else:
                d.rectangle((10, 35, 89, 65), fill="red")
            rotated = im.rotate(28, Image.Resampling.NEAREST)
            p = plan(rotated, height=64)
            self.assertEqual([v["template"] for v in p["parts"]], [code])

    def test_conservative_pricing_and_impossible_budget(self):
        im = Image.new("RGBA", (10, 10))
        d = ImageDraw.Draw(im)
        d.rectangle((1, 1, 2, 8), fill="red")
        d.rectangle((7, 1, 8, 8), fill="blue")
        with self.assertRaises(ValueError):
            plan(im, height=8, budget=20, unit=10)
        new = plan(im, height=8, budget=40)
        self.assertEqual(Counter(p["template"] for p in new["parts"]), {BOX: 2})

    def test_fixed_foreground_guide_cost_order_and_alpha(self):
        im = Image.new("RGBA", (33, 33))
        d = ImageDraw.Draw(im)
        d.ellipse((2, 2, 30, 30), fill="bisque")
        d.ellipse((15, 14, 17, 16), fill="black")
        guide = {
            "name": "瞳孔",
            "shape": "ellipse",
            "center": [16, 15],
            "size": [3, 3],
            "sample": [16, 15],
        }
        result = plan(im, height=29, budget=60, guides=[guide])
        last = result["parts"][-1]
        self.assertEqual((last["template"], last["name"], last["color"]), (CYLINDER, "瞳孔", "#000000"))
        self.assertLess(last["position"][1], result["parts"][0]["position"][1])
        self.assertTrue(budget_report(result["parts"], result["budget"])["within_limit"])
        with self.assertRaisesRegex(ValueError, "transparent"):
            plan(im, height=29, budget=60, guides=[dict(guide, center=[1, 1])])
        with self.assertRaisesRegex(ValueError, "entire budget"):
            plan(im, height=29, budget=20, guides=[guide])


if __name__ == "__main__":
    unittest.main()
