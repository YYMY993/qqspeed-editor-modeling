"""Fit editable native flat shapes to an indexed reference, using NumPy and Pillow only."""

import math
from collections import deque
from dataclasses import dataclass

import numpy as np
from shape_support import BOX, CYLINDER, PRISM


@dataclass(frozen=True)
class Shape:
    code: str
    x: float
    y: float
    w: float
    h: float
    angle: float = 0.0

    def part(self, color, width, height, cell, thickness, depth, index):
        a = self.angle
        half_cos, half_sin = math.cos(a / 2), math.sin(a / 2)
        center = [(self.x - width / 2) * cell, depth, (height - self.y) * cell]
        w, h = self.w * cell, self.h * cell
        if self.code == BOX:
            rotation = [half_cos, 0.0, half_sin, 0.0]
            scale = [w, thickness, h]
        else:
            k = math.sqrt(0.5)
            rotation = [half_cos * k, half_cos * k, half_sin * k, -half_sin * k]
            scale = [w, h, thickness]
        if self.code == PRISM:
            # The XY face spans sqrt(3)/2 by 3/4, with its bounding center 1/8 above the pivot.
            center[0] -= math.sin(a) * h / 6
            center[2] -= math.cos(a) * h / 6
            scale = [w / (math.sqrt(3) / 2), h / 0.75, thickness]
        return {
            "name": f"色面 {index + 1}",
            "template": self.code,
            "position": [float(v) for v in center],
            "rotation": rotation,
            "scale": [float(v) for v in scale],
            "color": color,
            "collision": False,
        }

    def pixels(self, width, height):
        """Centers inside the same native front-face mesh, in top-down image coordinates."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        dx = (abs(c) * self.w + abs(s) * self.h) / 2
        dy = (abs(s) * self.w + abs(c) * self.h) / 2
        left, right = max(0, math.floor(self.x - dx)), min(width, math.ceil(self.x + dx))
        top, bottom = max(0, math.floor(self.y - dy)), min(height, math.ceil(self.y + dy))
        if left >= right or top >= bottom:
            return np.empty(0, dtype=np.int32)
        yy, xx = np.ogrid[top:bottom, left:right]
        x, y = xx + 0.5 - self.x, yy + 0.5 - self.y
        u, v = (x * c + y * s) / self.w, (-x * s + y * c) / self.h
        if self.code == BOX:
            keep = (abs(u) <= 0.500001) & (abs(v) <= 0.500001)
        elif self.code == PRISM:
            keep = (v <= 0.500001) & (abs(u) <= (v + 0.5) / 2 + 0.000001)
        else:
            # The preview's cylinder has 20 sides, with a vertex on its local +X axis.
            theta = (np.arctan2(v, u) % (math.pi / 10)) - math.pi / 20
            keep = 2 * np.hypot(v, u) * np.cos(theta) <= math.cos(math.pi / 20) + 1e-6
        iy, ix = np.nonzero(keep)
        return ((iy + top) * width + ix + left).astype(np.int32)


def rectangles(bitmap):
    """Merge identical foreground runs on successive rows."""
    active, finished = {}, []
    for y, row in enumerate(bitmap):
        edges = np.flatnonzero(np.diff(np.r_[0, row, 0].astype(int))).tolist()
        runs = set(zip(edges[::2], edges[1::2]))
        for left, right in sorted(active.keys() - runs):
            y0 = active.pop((left, right))
            finished.append((left, y0, right - left, y - y0))
        for span in runs - active.keys():
            active[span] = y
    for (left, right), y0 in sorted(active.items()):
        finished.append((left, y0, right - left, len(bitmap) - y0))
    return finished


def box_cover(bitmap):
    horizontal = rectangles(bitmap)
    vertical = [(y, x, h, w) for x, y, w, h in rectangles(bitmap.T)]
    return min((horizontal, vertical), key=len)


def islands(bitmap):
    """Four-connected indexed regions, including islands inside a transparent hole."""
    height, width = bitmap.shape
    remaining = set(np.flatnonzero(bitmap).tolist())
    while remaining:
        first = remaining.pop()
        todo = deque([first])
        found = []
        while todo:
            i = todo.pop()
            found.append(i)
            y, x = divmod(i, width)
            for j, inside in (
                (i - 1, x > 0),
                (i + 1, x + 1 < width),
                (i - width, y > 0),
                (i + width, y + 1 < height),
            ):
                if inside and j in remaining:
                    remaining.remove(j)
                    todo.append(j)
        yield np.asarray(found, dtype=np.int32)


def straight_cover(ids, width):
    y, x = np.divmod(ids, width)
    x0, y0 = int(x.min()), int(y.min())
    bitmap = np.zeros((y.max() - y0 + 1, x.max() - x0 + 1), bool)
    bitmap[y - y0, x - x0] = True
    return [
        Shape(BOX, x0 + left + w / 2, y0 + top + h / 2, w, h) for left, top, w, h in box_cover(bitmap)
    ]


def candidates(ids, width, subdivide=False, extra_angles=()):
    """PCA, bounding axes and section centroids supply oriented candidate silhouettes."""
    y, x = np.divmod(ids, width)
    x, y = x + 0.5, y + 0.5
    if len(ids) < 3:
        return
    mx, my = x.mean(), y.mean()
    ux, uy = x - mx, y - my
    angle = 0.5 * math.atan2(2 * np.dot(ux, uy), np.dot(ux, ux) - np.dot(uy, uy))
    angles = [0.0]
    if abs(math.sin(2 * angle)) > 0.035:
        angles.append(angle)
    angles.extend(extra_angles)
    for a in angles:
        co, si = math.cos(a), math.sin(a)
        u, v = ux * co + uy * si, -ux * si + uy * co
        u0, u1, v0, v1 = u.min(), u.max(), v.min(), v.max()
        cw, ch = u1 - u0 + 1, v1 - v0 + 1
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        cx, cy = mx + co * cu - si * cv, my + si * cu + co * cv
        yield Shape(BOX, cx, cy, cw, ch, a)
        for shrink in (0, 0.6, 1.25):
            w, h = max(0.8, cw - shrink), max(0.8, ch - shrink)
            yield Shape(CYLINDER, cx, cy, w, h, a)
            for turn in (0, 1, 2, 3):
                tw, th = (h, w) if turn % 2 else (w, h)
                yield Shape(PRISM, cx, cy, tw, th, a + turn * math.pi / 2)
        if subdivide:
            for factor in (0.82, 0.6):
                yield Shape(BOX, cx, cy, cw * factor, ch * factor, a)
                yield Shape(CYLINDER, cx, cy, cw * factor, ch * factor, a)


def best_single(ids, subject, width, height):
    if len(ids) < 4:
        return None
    best, score = None, 0.925
    region = np.zeros(len(subject), bool)
    region[ids] = True
    trials = {}

    def measure(shape):
        nonlocal best, score
        px = shape.pixels(width, height)
        if not len(px):
            return 0
        n = int(region[px].sum())
        iou = n / (len(ids) + len(px) - n)
        if iou > score and n == len(px):
            best, score = shape, iou
        return iou

    extra = []
    if len(ids) >= 40:
        y, x = np.divmod(ids, width)
        # Straight outline edges of a triangle provide a stable orientation even when
        # its nearly symmetric second moments admit several competing principal axes.
        order = np.lexsort((x, y))
        points = np.stack([x[order], y[order]], axis=1)
        starts = np.r_[True, np.diff(points[:, 1]) != 0]
        ends = np.r_[np.diff(points[:, 1]) != 0, True]
        boundary = sorted(set(map(tuple, points[starts | ends])))

        def chain(seq):
            path = []
            for p in seq:
                while len(path) > 1:
                    o, b = path[-2:]
                    turn = (b[0] - o[0]) * (p[1] - o[1]) - (b[1] - o[1]) * (p[0] - o[0])
                    if turn > 0:
                        break
                    path.pop()
                path.append(p)
            return path[:-1]

        hull = chain(boundary) + chain(reversed(boundary))
        edges = sorted(
            (
                (math.hypot(q[1] - p[1], q[0] - p[0]), math.atan2(q[1] - p[1], q[0] - p[0]))
                for p, q in zip(hull, hull[1:] + hull[:1])
            ),
            reverse=True,
        )
        for length, a in edges[:4]:
            if length >= 6 and all(abs(math.sin(a - b)) > 0.06 for b in extra):
                extra.append(a)
    for shape in candidates(ids, width, extra_angles=extra):
        iou = measure(shape)
        if score == 1:
            return best
        if iou > trials.get(shape.code, (0.88, None))[0]:
            trials[shape.code] = (iou, shape)
    # Rasterized rotated edges stair-step around their geometric axes. Fit their interior
    # envelope instead of painting transparent border pixels to gain a single piece.
    if len(ids) >= 20:
        for _, shape in trials.values():
            for dt in (0, -0.02, 0.02):
                a = shape.angle + dt
                cx, cy = shape.x, shape.y
                if shape.code == PRISM:
                    iy, ix = np.divmod(ids, width)
                    cx = ix.mean() + 0.5 + math.sin(a) * shape.h / 6
                    cy = iy.mean() + 0.5 - math.cos(a) * shape.h / 6
                for inset in (0, 0.65, 1.3, 1.95, 2.6, 3.2, 3.8):
                    w, h = max(0.7, shape.w - inset), max(0.7, shape.h - inset)
                    for dx, dy in ((0, 0), (0.3, 0), (-0.3, 0), (0, 0.3), (0, -0.3)):
                        measure(Shape(shape.code, cx + dx, cy + dy, w, h, a))
    return best


def detailed(indices):
    height, width = indices.shape
    flat = indices.ravel()
    subject = flat >= 0
    result = []
    for color in np.unique(flat[subject]):
        for ids in islands(indices == color):
            boxes = straight_cover(ids, width)
            single = best_single(ids, subject, width, height) if len(boxes) > 1 else None
            result.extend((s, int(color)) for s in ([single] if single else boxes))
    return result


def protected_weights(indices, protected):
    valid = indices >= 0
    edges = np.zeros(valid.shape, bool)
    for axis in (0, 1):
        diff = np.diff(indices, axis=axis) != 0
        if axis == 0:
            edges[1:] |= diff
            edges[:-1] |= diff
        else:
            edges[:, 1:] |= diff
            edges[:, :-1] |= diff
    return (1.0 + 0.35 * edges + 2.5 * protected + 0.75 * (protected & edges)).ravel()


def refine_layers(result, shape_pixels, subject, target, palette, weights):
    """Improve already-budgeted strokes with upper layers masked and lower layers restored."""
    occupied = [shape_pixels(s) for s, _ in result]
    for step in (1.0, 0.45):
        blocked = np.zeros(len(subject), bool)
        for i in range(len(result) - 1, -1, -1):
            shape, color = result[i]
            behind = np.full(len(subject), -1, int)
            for j in range(i):
                behind[occupied[j]] = result[j][1]
            base_error = np.where(
                behind < 0, 100000.0, np.sum((target - palette[np.maximum(behind, 0)]) ** 2, axis=1)
            )

            def evaluate(px, color=color, blocked=blocked, base_error=base_error):
                if not len(px) or not subject[px].all():
                    return -math.inf, color
                visible = px[~blocked[px]]
                if not len(visible):
                    return 0.0, color
                shade = np.average(target[visible], axis=0, weights=weights[visible])
                tone = int(np.sum((palette - shade) ** 2, axis=1).argmin())
                gain = np.sum(
                    weights[visible]
                    * (base_error[visible] - np.sum((target[visible] - palette[tone]) ** 2, axis=1))
                )
                return float(gain), tone

            top, color = evaluate(occupied[i])
            current = shape
            for group in ("xy", "size", "angle"):
                # Search directions against the original value within this group.
                s = current
                if group == "xy":
                    dx = max(0.5, s.w * 0.1) * step
                    dy = max(0.5, s.h * 0.1) * step
                    variants = [
                        Shape(s.code, s.x + x, s.y + y, s.w, s.h, s.angle)
                        for x, y in ((dx, 0), (-dx, 0), (0, dy), (0, -dy))
                    ]
                elif group == "size":
                    d = 0.19 * step
                    variants = [
                        Shape(s.code, s.x, s.y, s.w * w, s.h * h, s.angle)
                        for w, h in (
                            (1 + d, 1),
                            (1 - d, 1),
                            (1, 1 + d),
                            (1, 1 - d),
                            (1 + d, 1 + d),
                            (1 - d, 1 - d),
                        )
                    ]
                else:
                    variants = [
                        Shape(s.code, s.x, s.y, s.w, s.h, s.angle + a * step)
                        for a in (math.pi / 16, -math.pi / 16)
                    ]
                for trial in variants:
                    px = shape_pixels(trial)
                    gain, tone = evaluate(px)
                    if gain > top + 1e-5:
                        top, color, current, occupied[i] = gain, tone, trial, px
            result[i] = (current, color)
            blocked[occupied[i]] = True
    return result


def budget_fit(indices, palette, protected, rates, limit, exact, fixed=None):
    """Paint from weighted residuals. All candidates stay inside the sampled alpha mask."""
    height, width = indices.shape
    flat = indices.ravel()
    subject = flat >= 0
    weights = protected_weights(indices, protected)
    target = palette[np.maximum(flat, 0)].astype(float)
    count = len(flat)
    chroma = target.max(axis=1) - target.min(axis=1)
    luminance = target @ np.array([0.25, 0.5, 0.25])
    # Accents such as a pink mouth, dark pupil or colored sleeve stripe can be tiny.
    weights *= 1.0 + protected.ravel() * (0.9 * (luminance < 80) + 0.85 * (chroma > 55))
    if fixed is not None:
        weights[fixed] *= 0.01
    seen = set()
    shapes = []
    colors = []
    spans = []
    losses = []
    costs = []

    def offer(shape, color=None):
        key = (
            shape.code,
            round(shape.x, 2),
            round(shape.y, 2),
            round(shape.w, 2),
            round(shape.h, 2),
            round(shape.angle % (2 * math.pi), 3),
            color,
        )
        if key in seen:
            return
        seen.add(key)
        px = shape.pixels(width, height)
        if not len(px) or not subject[px].all():
            return
        if color is None:
            average = np.average(target[px], axis=0, weights=weights[px])
            color = int(np.sum((palette - average) ** 2, axis=1).argmin())
        loss = np.sum(weights[px] * np.sum((target[px] - palette[color]) ** 2, axis=1))
        shapes.append(shape)
        colors.append(color)
        spans.append(px)
        losses.append(loss)
        costs.append(rates[shape.code])

    for shape, color in exact:
        offer(shape, color)

    def split(ids, color, level):
        if len(ids) < 6:
            return
        for shape in candidates(ids, width, subdivide=True):
            offer(shape, color)
        if level and len(ids) >= 30:
            y, x = np.divmod(ids, width)
            # Both axis cuts retain curved color bands and permit large overlapping underpaint.
            for v in (x, y):
                mid = (v.min() + v.max()) / 2
                if v.min() < v.max():
                    split(ids[v <= mid], color, level - 1)
                    split(ids[v > mid], color, level - 1)

    for ids in islands(indices >= 0):
        split(ids, None, 3)
        for s in straight_cover(ids, width):
            offer(s)
    for color in np.unique(flat[subject]):
        for ids in islands(indices == color):
            split(ids, int(color), 2)
    # Long ink strokes often join the hair at one end. Fit local portions as well as
    # the whole connected ink region, particularly around the author's priority rectangles.
    py, px = np.where(protected)
    if len(px):
        for side in sorted({max(5, height // 10), max(8, height // 5)}):
            for top in range(max(0, py.min() - side), min(height, py.max() + 1), max(3, side // 2)):
                for left in range(max(0, px.min() - side), min(width, px.max() + 1), max(3, side // 2)):
                    window = indices[top : top + side, left : left + side]
                    if not protected[top : top + side, left : left + side].any():
                        continue
                    for color in np.unique(window[window >= 0]):
                        if not (
                            palette[color].max() - palette[color].min() > 40
                            or palette[color].mean() < 110
                        ):
                            continue
                        wy, wx = np.where(window == color)
                        if len(wy) < 4:
                            continue
                        ids = ((wy + top) * width + wx + left).astype(np.int32)
                        for shape in candidates(ids, width):
                            offer(shape, int(color))
    if not spans:
        raise ValueError("No shapes fit the subject")
    starts = np.cumsum([0] + [len(px) for px in spans[:-1]], dtype=np.int64)
    every = np.concatenate(spans)
    costs = np.array(costs)
    losses = np.array(losses)
    # A missing foreground pixel represents a missing piece of the silhouette.
    error = np.where(subject, 100000.0 * weights, 0.0)
    painted = fixed.copy() if fixed is not None else np.zeros(count, bool)
    result = []
    remaining = limit
    while remaining >= costs.min() - 1e-8:
        gain = np.add.reduceat(error[every], starts) - losses
        gain[costs > remaining + 1e-8] = -np.inf
        pick = int(np.argmax(gain / costs))
        if gain[pick] < 1e-6:
            break
        shape, color, px = shapes[pick], colors[pick], spans[pick]
        result.append((shape, color))
        remaining -= costs[pick]
        painted[px] = True
        error[px] = weights[px] * np.sum((target[px] - palette[color]) ** 2, axis=1)

    def coverage_ok(parts):
        covered = fixed.copy() if fixed is not None else np.zeros(count, bool)
        for shape, _ in parts:
            covered[shape.pixels(width, height)] = True
        return covered[subject].mean() >= 0.90

    coverage = painted[subject].mean()
    if coverage < 0.90:
        raise ValueError(
            f"Budget leaves {1 - coverage:.1%} of the subject empty at this sampling resolution; "
            "use a different sampling height or simplify the outline"
        )
    if len(result) <= 512:
        polished = refine_layers(
            result.copy(), lambda s: s.pixels(width, height), subject, target, palette, weights
        )
        if coverage_ok(polished):
            return polished
    return result
