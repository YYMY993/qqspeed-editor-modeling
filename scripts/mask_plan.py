"""Convert an isolated subject to a budgeted plan of editable native flat shapes."""

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from local_group import check, write_new
from mixed_shapes import Shape, box_cover, budget_fit, detailed, rectangles
from PIL import Image, ImageColor
from shape_support import BOX, CYLINDER, PRISM

__all__ = ["make_plan", "prepare", "rectangles"]


def cartoon_palette(im, protected, colors):
    """Cluster original opaque colors before downsampling can mute ink and saturated accents."""
    arr = np.asarray(im)
    rgb = arr[:, :, :3][arr[:, :, 3] >= 128].astype(np.int32)
    priority = np.asarray(protected)[arr[:, :, 3] >= 128] > 0
    stride = max(1, len(rgb) // 50000)
    rgb = rgb[::stride]
    weights = 1 + 2 * priority[::stride]
    bins = (rgb[:, 0] // 8) * 1024 + (rgb[:, 1] // 8) * 32 + rgb[:, 2] // 8
    used, idx = np.unique(bins, return_inverse=True)
    counts = np.bincount(idx, weights=weights)
    centers = np.stack(
        [np.bincount(idx, weights=weights * rgb[:, i]) / counts for i in range(3)], axis=1
    )
    palette = [centers[np.argmax(counts)]]
    best = np.sum((centers - palette[0]) ** 2, axis=1)
    for _ in range(1, min(colors, len(used))):
        seed = int(np.argmax(np.sqrt(counts) * best))
        palette.append(centers[seed])
        best = np.minimum(best, np.sum((centers - palette[-1]) ** 2, axis=1))
    palette = np.asarray(palette)
    for _ in range(6):
        labels = np.sum((centers[:, None] - palette) ** 2, axis=2).argmin(axis=1)
        for i in range(len(palette)):
            sel = labels == i
            if sel.any():
                palette[i] = np.average(centers[sel], axis=0, weights=counts[sel])
    return np.rint(palette).astype(np.uint8)


def prepare(source, height, colors, protect_boxes, mixed=False):
    with Image.open(source) as opened:
        im = opened.convert("RGBA")
    alpha = im.getchannel("A")
    check(
        alpha.getextrema()[0] < 128 and alpha.getextrema()[1] >= 128,
        "Supply an isolated subject on transparency",
    )
    bounds = alpha.point(lambda a: 255 if a >= 128 else 0).getbbox()
    protected = Image.new("L", im.size)
    for rectangle in protect_boxes:
        check(
            len(rectangle) == 4, "A protected rectangle needs x,y,width,height in original image pixels"
        )
        x, y, w, h = rectangle
        check(
            x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= im.width and y + h <= im.height,
            "Protected rectangle falls outside the original image",
        )
        protected.paste(255, (x, y, x + w, y + h))
    im = im.crop(bounds)
    protected = protected.crop(bounds)
    width = max(1, round(im.width * height / im.height))
    check(width <= 1024, "The subject is too wide for the selected sampling height")
    palette = cartoon_palette(im, protected, colors) if mixed else None
    im = im.resize((width, height), Image.Resampling.LANCZOS)
    priority = np.asarray(protected.resize(im.size, Image.Resampling.NEAREST)) > 0
    arr = np.asarray(im)
    mask = arr[:, :, 3] >= 128
    check(mask.any(), "No opaque subject at this resolution")
    rgb = arr[:, :, :3][mask]
    if mixed:
        indices = np.full(mask.shape, -1, dtype=int)
        # Chunking bounds the distance array for the largest supported inputs.
        labels = []
        for start in range(0, len(rgb), 2048):
            distances = rgb[start : start + 2048, None].astype(np.int32) - palette.astype(np.int32)
            labels.append(np.sum(distances**2, axis=2).argmin(axis=1))
        indices[mask] = np.concatenate(labels)
        return indices, palette, priority
    extra = arr[:, :, :3][priority & mask]
    samples = np.concatenate([rgb, extra, extra])
    strip = Image.fromarray(samples.reshape(-1, 1, 3))
    quantized = strip.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    palette = np.asarray(quantized.getpalette(), dtype=np.uint8).reshape(-1, 3)
    indices = np.full(mask.shape, -1, dtype=int)
    indices[mask] = np.asarray(quantized).ravel()[: len(rgb)]
    return indices, palette, priority


def accents_from_source(source, guides, width, height):
    """Convert artist-marked original-image strokes to native geometry on the same coordinate frame."""
    if not guides:
        return []
    if hasattr(source, "seek"):
        source.seek(0)
    with Image.open(source) as opened:
        image = opened.convert("RGBA")
    alpha = np.asarray(image)[:, :, 3] >= 128
    left, top, right, bottom = image.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
    sx, sy = width / (right - left), height / (bottom - top)
    codes = {"ellipse": CYLINDER, "box": BOX, "triangle": PRISM}
    result = []
    for g in guides:
        check(
            isinstance(g, dict)
            and set(g) <= {"name", "shape", "center", "size", "angle", "color", "sample"}
            and g.get("shape") in codes,
            "Unknown guide shape or property",
        )
        name = g.get("name")
        check(isinstance(name, str) and name.strip(), "Each guide needs a feature name")
        center, size = g.get("center", []), g.get("size", [])
        check(
            isinstance(center, list)
            and isinstance(size, list)
            and len(center) == 2
            and len(size) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in center + size)
            and min(size) > 0,
            "Guide center/size must be finite x,y and positive width,height",
        )
        angle = g.get("angle", 0)
        check(type(angle) in (int, float) and math.isfinite(angle), "Invalid guide angle")
        a = math.radians(angle)
        raw = Shape(codes[g["shape"]], *center, *size, a)
        projected = raw.pixels(image.width, image.height)
        dx = (abs(math.cos(a)) * size[0] + abs(math.sin(a)) * size[1]) / 2
        dy = (abs(math.sin(a)) * size[0] + abs(math.cos(a)) * size[1]) / 2
        check(
            center[0] - dx >= 0
            and center[0] + dx <= image.width
            and center[1] - dy >= 0
            and center[1] + dy <= image.height
            and len(projected)
            and alpha.ravel()[projected].all(),
            f"Guide {name} reaches transparent pixels or lies outside the source",
        )
        check(("color" in g) != ("sample" in g), "Give each guide one color or one reference sample")
        if "sample" in g:
            xy = g["sample"]
            check(
                isinstance(xy, list)
                and len(xy) == 2
                and all(type(v) is int for v in xy)
                and 0 <= xy[0] < image.width
                and 0 <= xy[1] < image.height
                and alpha[xy[1], xy[0]],
                "Guide color sample must be an opaque source pixel",
            )
            rgb = image.getpixel(tuple(xy))[:3]
        else:
            check(
                isinstance(g["color"], str) and len(g["color"]) == 7 and g["color"].startswith("#"),
                "Guide color must use #RRGGBB",
            )
            rgb = ImageColor.getrgb(g["color"])
        shape = Shape(
            raw.code, (center[0] - left) * sx, (center[1] - top) * sy, size[0] * sx, size[1] * sy, a
        )
        result.append((shape, "#" + bytes(rgb).hex(), name))
    return result


def make_plan(
    source,
    title,
    height,
    colors,
    world_height,
    thickness,
    budget=None,
    unit=None,
    *,
    mode="mixed",
    protect_boxes=(),
    rate_evidence=None,
    guides=(),
):
    check(2 <= height <= 256 and 2 <= colors <= 64, "Use height 2..256 and 2..64 colors")
    check(
        all(math.isfinite(v) and v > 0 for v in (world_height, thickness)),
        "Positive finite dimensions required",
    )
    check(mode in ("mixed", "boxes"), "Use mixed or boxes")
    check(
        unit is None or (budget is not None and math.isfinite(unit) and unit > 0),
        "A unit estimate requires a budget",
    )
    check(budget is None or (math.isfinite(budget) and budget > 0), "Use a positive budget")
    indices, palette, priority = prepare(source, height, colors, protect_boxes, mixed=mode == "mixed")
    height, width = indices.shape
    cell = world_height / height
    check(not guides or mode == "mixed", "Feature guides require mixed mode")
    fixed = accents_from_source(source, guides, width, height)
    if mode == "boxes":
        fitted = []
        for color in np.unique(indices[indices >= 0]):
            for x, y, w, h in box_cover(indices == color):
                fitted.append((Shape(BOX, x + w / 2, y + h / 2, w, h), int(color)))
    else:
        fitted = detailed(indices)
    budget_data = None
    if budget is not None:
        from shape_budget import budget_report

        codes = (BOX,) if mode == "boxes" else (BOX, CYLINDER, PRISM)
        budget_data = {"limit": budget}
        if unit is not None:
            budget_data["unit_estimates"] = {code: unit for code in codes}
        if rate_evidence is not None:
            budget_data["rate_evidence"] = rate_evidence
        # Run the same rate/evidence checks as the native writer before an expensive search.
        bill = budget_report([{"template": c, "collision": False} for c in codes], budget_data)
        rates = {row["template"]: row["unit_rate"] for row in bill["rows"]}
        guide_cost = sum(rates[s.code] for s, _, _ in fixed)
        check(guide_cost < budget or not fixed, "The reserved features consume the entire budget")
        cost = sum(rates[s.code] for s, _ in fitted) + guide_cost
        if cost > budget and mode == "mixed":
            covered = np.zeros(indices.size, bool)
            for shape, _, _ in fixed:
                covered[shape.pixels(width, height)] = True
            fitted = budget_fit(
                indices, palette.astype(float), priority, rates, budget - guide_cost, fitted, covered
            )
        cost = sum(rates[s.code] for s, _ in fitted) + guide_cost
        check(cost <= budget + 1e-8, f"{len(fitted)} pieces; estimate {cost:g} exceeds {budget:g}")
    layers = [(s, "#" + bytes(palette[c]).hex(), None) for s, c in fitted] + fixed
    count = len(layers)
    parts = []
    for i, (s, color, name) in enumerate(layers):
        # Keep front-to-back order and cap the depth of the stack independently of piece count.
        depth = -i * thickness * 0.7 / max(1, count - 1) if mode == "mixed" else 0
        part = s.part(color, width, height, cell, thickness, depth, i)
        if name:
            part["name"] = name
        parts.append(part)
    plan = {"name": title, "parts": parts}
    if budget_data is not None:
        plan["budget"] = budget_data
    return plan


def rectangle_argument(value):
    try:
        fields = tuple(int(v) for v in value.split(","))
        if len(fields) == 4:
            return fields
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected x,y,width,height in original image pixels")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--name", required=True)
    cli.add_argument("--height", type=int, default=64, help="Number of sample rows")
    cli.add_argument("--colors", type=int, default=8)
    cli.add_argument("--world-height", type=float, required=True)
    cli.add_argument("--thickness", type=float, default=0.08)
    cli.add_argument(
        "--mode",
        choices=("mixed", "boxes"),
        default="mixed",
        help="Fit flat cylinders, prisms and boxes, or use the historical rectangle-only method",
    )
    cli.add_argument(
        "--protect-box",
        type=rectangle_argument,
        action="append",
        default=[],
        help="x,y,width,height in the uncropped original image, repeat for faces or small accessories",
    )
    cli.add_argument("--budget", type=float)
    cli.add_argument("--unit-estimate", type=float)
    cli.add_argument(
        "--rate-evidence", type=Path, help="JSON calibration evidence for a custom estimate"
    )
    cli.add_argument(
        "--guides", type=Path, help="JSON list of authored foreground strokes in source pixels"
    )
    args = cli.parse_args()
    try:
        evidence = (
            json.loads(args.rate_evidence.read_text(encoding="utf-8-sig"))
            if args.rate_evidence
            else None
        )
        guides = json.loads(args.guides.read_text(encoding="utf-8-sig")) if args.guides else []
        check(isinstance(guides, list), "Expected a JSON list of foreground guide strokes")
        plan = make_plan(
            args.source,
            args.name,
            args.height,
            args.colors,
            args.world_height,
            args.thickness,
            args.budget,
            args.unit_estimate,
            mode=args.mode,
            protect_boxes=args.protect_box,
            rate_evidence=evidence,
            guides=guides,
        )
        payload = json.dumps(plan, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
            "utf-8"
        )
        write_new(args.output, payload)
        counts = Counter(p["template"] for p in plan["parts"])
        print(f"{len(plan['parts'])} native parts: {dict(counts)}. Compare front and angled views.")
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
