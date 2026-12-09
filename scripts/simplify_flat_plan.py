"""Reduce a layered 2D plan under a budget and report front silhouette and color changes."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from local_group import check, read_json, write_new
from native_card import IDENTITY, build
from native_preview import BOX, CYLINDER, PRISM, CAMERAS, mesh, rotation, unit
from shape_budget import budget_report, collision_scope, native_parts

LINE_NAMES = ("墨边", "描边", "轮廓线", "眼线", "睫毛", "outline", "lineart")


class BudgetUnmet(ValueError):
    """The nonempty plan and the retained parts cost more than the allowed budget."""


def hull(points):
    pts = sorted(set(map(tuple, points)))
    def half(sequence):
        side = []
        for p in sequence:
            while len(side) >= 2:
                a,b = side[-2:]
                if (b[0]-a[0])*(p[1]-a[1]) > (b[1]-a[1])*(p[0]-a[0]):
                    break
                side.pop()
            side.append(p)
        return side
    return half(pts)[:-1]+half(reversed(pts))[:-1]


def interiors_overlap(a, b):
    """Convex face interiors must overlap; a shared outline alone has no area."""
    eps = 1e-9
    if np.any(np.minimum(a.max(0), b.max(0)) - np.maximum(a.min(0), b.min(0)) <= eps):
        return False
    for polygon in (a,b):
        edges = np.roll(polygon,-1,axis=0)-polygon
        axes = np.column_stack((-edges[:,1],edges[:,0])) / np.linalg.norm(edges,axis=1)[:,None]
        left,right = a@axes.T,b@axes.T
        if np.any(np.minimum(left.max(0),right.max(0)) - np.maximum(left.min(0),right.min(0)) <= eps):
            return False
    return True


def layers(parts, pixels, view="front"):
    outlines, depths, colors = [], [], []
    toward = unit(np.asarray(CAMERAS[view],dtype=float))
    across = unit(np.cross([0,0,1],toward))
    projection = np.array([across,np.cross(toward,across)]).T
    for part in parts:
        code = part["template"]
        check(code in (BOX,CYLINDER,PRISM), f"Expected a layered box, disk or triangular prism: {code}")
        frame = rotation(part.get("rotation", IDENTITY["Rotation"]))
        depth_axis = np.argmax(np.abs(frame[1]))
        check(abs(frame[1,depth_axis]) > .999999, "Only front-facing flat layers are supported")
        if code != BOX:
            check(depth_axis == 2, "Disk or triangular end face must face the viewer")
        verts = (mesh(code).reshape(-1,3)*part["scale"])@frame.T + part["position"]
        ext = np.ptp(verts,axis=0)
        check(ext[1] <= max(ext[0],ext[2])*.5, "Use a 2D layered plan, not a volumetric scene")
        outlines.append(np.asarray(hull(verts@projection),dtype=float))
        depths.append(verts[:,1].min())
        color = part.get("color")
        check(isinstance(color,str) and len(color)==7 and color.startswith("#"), "Expected explicit #RRGGBB colors")
        colors.append(tuple(bytes.fromhex(color[1:])))
    points = np.concatenate(outlines)
    left,bottom = np.min(points,axis=0)
    right,top = np.max(points,axis=0)
    scale = (pixels-4)/max(right-left,top-bottom)
    size = (int(np.ceil((right-left)*scale))+5,int(np.ceil((top-bottom)*scale))+5)
    masks = []
    # Increasing layer number is nearer the front camera (negative world Y).
    order = sorted(range(len(parts)),key=lambda i:-depths[i])
    for rank,i in enumerate(order):
        previous = rank-1
        while view == "front" and previous >= 0:
            j = order[previous]
            if depths[j]-depths[i] > 1e-8:
                break
            if colors[i] != colors[j] and interiors_overlap(outlines[i],outlines[j]):
                raise ValueError(f"Overlapping different-color coplanar parts {parts[j]['name']!r} and "
                                 f"{parts[i]['name']!r}. Separate their front faces along Y before simplifying.")
            previous -= 1
        img = Image.new("1",size)
        poly = [(round((x-left)*scale)+2,round((top-z)*scale)+2) for x,z in outlines[i]]
        ImageDraw.Draw(img).polygon(poly,fill=1)
        masks.append(np.flatnonzero(np.asarray(img).ravel()))
    return order, masks, np.array([(0,0,0)]+[colors[i] for i in order],dtype=float), size


def fronts(active, masks, size):
    top = np.zeros(size[0]*size[1],dtype=np.int32)
    behind = np.zeros_like(top)
    for k,idx in enumerate(masks):
        if active[k]:
            behind[idx] = top[idx]
            top[idx] = k+1
    return top,behind


def line_weights(target, colors, size):
    """Find existing high-contrast color boundaries and the visible outside edge at two scales."""
    grid = target.reshape(size[::-1])
    edges = np.zeros_like(grid,dtype=bool)
    inside = grid!=0
    for axis in (0,1):
        a,b = (np.s_[:-1,:],np.s_[1:,:]) if axis==0 else (np.s_[:,:-1],np.s_[:,1:])
        different = np.max(np.abs(colors[grid[a]]-colors[grid[b]]),axis=2) >= 36
        boundary = (inside[a] != inside[b]) | (inside[a] & inside[b] & different)
        edges[a] |= boundary
        edges[b] |= boundary
    binary = Image.fromarray(edges.astype(np.uint8)*255)
    near = np.asarray(binary.filter(ImageFilter.MaxFilter(3))) > 0
    wide = np.asarray(binary.filter(ImageFilter.MaxFilter(7))) > 0
    # Keep large fills meaningful while prioritizing a contrast boundary and its neighborhood.
    return (3 + 2*near + wide).ravel(), edges.ravel()


def merge_boxes(parts, locked):
    """Merge abutting, unrotated, equal-color boxes with the same thickness and disabled collisions."""
    rows = list(zip(parts,locked))
    for axis in (0,2,0):
        groups = {}
        for i,(part,keep) in enumerate(rows):
            if keep or part["template"]!=BOX or part.get("rotation",IDENTITY["Rotation"]) not in ([1,0,0,0],[-1,0,0,0]):
                continue
            other = 2-axis
            key = (part.get("color"),part.get("collision"),part["position"][1],part["scale"][1],
                   part["position"][other],part["scale"][other])
            groups.setdefault(key,[]).append(i)
        removed = set()
        for group in groups.values():
            ordered = sorted(group,key=lambda i:rows[i][0]["position"][axis])
            first = ordered[0]
            for i in ordered[1:]:
                a,b=rows[first][0],rows[i][0]
                lo = a["position"][axis]-a["scale"][axis]/2
                join = a["position"][axis]+a["scale"][axis]/2
                if abs(join-(b["position"][axis]-b["scale"][axis]/2)) > 1e-10:
                    first=i
                    continue
                hi = b["position"][axis]+b["scale"][axis]/2
                merged = dict(a,position=list(a["position"]),scale=list(a["scale"]))
                merged["position"][axis],merged["scale"][axis] = (hi+lo)/2,hi-lo
                rows[first] = (merged,False)
                removed.add(i)
        rows = [row for i,row in enumerate(rows) if i not in removed]
    return [p for p,_ in rows],[keep for _,keep in rows]


def front_metrics(target, top, colors, final_colors):
    subject = target != 0
    visible = top[subject] != 0
    old = colors[target[subject]]
    new = final_colors[top[subject]]
    same = visible & np.all(old == new,axis=1)
    errors = np.abs(old-new).mean(axis=1)/255
    errors[~visible] = 1
    iou, match, mean_error = float(visible.mean()),float(same.mean()),float(errors.mean())
    flags = []
    if iou < .9:
        flags.append("lost_over_10_percent_of_front_silhouette")
    if match < .75:
        flags.append("over_25_percent_of_front_subject_pixels_changed_color_or_disappeared")
    return {"silhouette_iou":round(iou,5), "front_exact_color_fraction":round(match,5),
            "front_mean_channel_error":round(mean_error,5), "front_subject_pixels":int(subject.sum()),
            "front_lost_pixels":int((~visible).sum()), "review_flags":flags}


def choose_layers(parts, budget, locked, pixels, refit_colors):
    original = budget_report(parts,budget)
    if original["within_limit"]:
        return list(parts), {"kept":len(parts), "removed":0, "silhouette_iou":1.0,
                             "front_exact_color_fraction":1.0, "front_mean_channel_error":0.0, "review_flags":[]}
    rates = {(row["template"],row["collision"]):row["unit_rate"] for row in original["rows"]}
    order, masks, colors, size = layers(parts,pixels)
    pieces = [parts[i] for i in order]
    costs = [rates[(p["template"],collision_scope(p))] for p in pieces]
    pinned = np.array([locked[i] for i in order])
    active = np.ones(len(pieces),dtype=bool)
    diffs = np.mean(abs(colors[:,None,:]-colors[None,:,:]),axis=2)/255
    # A light filled shape exposing its near-black backing is conspicuous even at a distance.
    light = colors.mean(axis=1)/255
    diffs += np.maximum(light[:,None]-light[None,:]-.40,0)*2
    diffs[0,1:] = diffs[1:,0] = 2.5
    angle_order, side_masks, _, side_size = layers(parts,pixels,"angle")
    check(angle_order == order,"Inconsistent layer ordering between projections")
    target,_ = fronts(active,masks,size)
    side_target,_ = fronts(active,side_masks,side_size)
    weights, front_edges = line_weights(target,colors,size)
    side_weights, side_edges = line_weights(side_target,colors,side_size)
    # A nearly occluded colored backing often supplies only a thin, crucial border.
    # Derive protection from the source at either view without introducing a new color.
    no_refit = pinned.copy()
    for labels, edge, sample_masks, emphasis in ((target,front_edges,masks,weights),
                                                  (side_target,side_edges,side_masks,side_weights)):
        visible = np.bincount(labels,minlength=len(colors))[1:]
        boundary = np.bincount(labels[edge],minlength=len(colors))[1:]
        backing = (visible>0) & (visible <= .45*np.array([len(m) for m in sample_masks])) & (boundary>.18*visible)
        line = (visible>0) & (boundary>.55*visible)
        no_refit |= backing | line
        emphasis += 3*np.r_[False,backing | line][labels] + 4*np.r_[False,pinned][labels]
    side_factor = .3*np.count_nonzero(target)/max(1,np.count_nonzero(side_target))
    total = original["estimate"]
    def removal_deltas(top,behind,source,emphasis):
        penalty = (diffs[source,behind]-diffs[source,top])*emphasis
        return np.bincount(top,weights=penalty,minlength=len(pieces)+1)[1:]
    while total+original["reserve"] > original["limit"]+1e-8:
        top, behind = fronts(active,masks,size)
        side_top, side_behind = fronts(active,side_masks,side_size)
        delta = removal_deltas(top,behind,target,weights)
        delta += side_factor*removal_deltas(side_top,side_behind,side_target,side_weights)
        coverage = np.bincount(top,minlength=len(colors))[1:]+np.bincount(side_top,minlength=len(colors))[1:]
        available = np.flatnonzero(active & ~pinned)
        if len(available)==0 or active.sum()<=1:
            raise BudgetUnmet("The protected parts and minimum nonempty model exceed the budget")
        k = min(available,key=lambda i:(delta[i]/costs[i],coverage[i]))
        active[k] = False
        total -= costs[k]
    # Reconsider previously-occluded fills after a covering part has been removed.
    for _ in range(24):
        top,behind = fronts(active,masks,size)
        old_side,_ = fronts(active,side_masks,side_size)
        gains = []
        for k in np.flatnonzero(~active):
            idx = masks[k][top[masks[k]] < k+1]
            change = ((diffs[target[idx],k+1]-diffs[target[idx],top[idx]])*weights[idx]).sum()
            if change < -1e-6:
                gains.append((change,k,idx))
        best = None
        for change,k,idx in sorted(gains,key=lambda item:item[0])[:8]:
            top2,behind2 = top.copy(),behind.copy()
            # Insertion also changes the second layer at pixels underneath existing front pieces.
            covered = masks[k][(top[masks[k]] > k+1) & (behind[masks[k]] < k+1)]
            behind2[covered] = k+1
            top2[idx],behind2[idx] = k+1,top[idx]
            deltas = removal_deltas(top2,behind2,target,weights)
            eligible = [j for j in np.flatnonzero(active & ~pinned)
                        if total+costs[k]-costs[j]+original["reserve"] <= original["limit"]+1e-8]
            if eligible:
                j = min(eligible,key=deltas.__getitem__)
                loss = change+deltas[j]
                proposal = active.copy()
                proposal[k],proposal[j] = True,False
                new_side,_ = fronts(proposal,side_masks,side_size)
                loss += side_factor*np.sum((diffs[side_target,new_side]-diffs[side_target,old_side])*side_weights)
                if loss < -1e-6 and (best is None or loss < best[0]):
                    best = (loss,k,j)
        if best is None:
            break
        _,added,removed = best
        active[added],active[removed] = True,False
        total += costs[added]-costs[removed]
    top,_ = fronts(active,masks,size)
    selected = {order[k]:dict(pieces[k]) for k in np.flatnonzero(active)}
    changed_colors = 0
    final_colors = colors.copy()
    if refit_colors:
        for k in np.flatnonzero(active & ~no_refit):
            visible = top == k+1
            if not visible.any():
                continue
            sample = np.bincount(target[visible],weights=weights[visible],minlength=len(colors))
            candidates = np.unique(np.r_[k+1,np.flatnonzero(sample)[np.flatnonzero(sample)>0]])
            loss = sample @ diffs[:,candidates]
            best = candidates[np.argmin(loss)]
            if sample @ diffs[:,k+1] > sample @ diffs[:,best]+1e-7:
                selected[order[k]]["color"] = pieces[best-1]["color"]
                final_colors[k+1] = colors[best]
                changed_colors += 1
    result = [selected[i] for i in sorted(selected)]
    return result, {"kept":len(result), "removed":len(parts)-len(result),
                    **front_metrics(target,top,colors,final_colors),
                    "protected_parts":int(pinned.sum()), "recolor_locked_parts":int(no_refit.sum()),
                    "refitted_colors":changed_colors, "front_comparison_grid":size}


def checked_appearance(before, after, pixels):
    from compare_appearance import compare_cards

    audits = []
    for size in sorted({max(128,pixels//2), max(640,pixels)}):
        report,_ = compare_cards(before,after,size=size,views=("front","angle"),save_images=False)
        views = {}
        for name,row in report["views"].items():
            stats = row["global"]
            views[name] = {"silhouette_iou":stats["silhouette_iou"], "mean_delta_e":stats["mean_delta_e"],
                           "outer_dark":stats["outer_dark"], "inner_dark":stats["inner_dark"], "color_edges":stats["color_edges"],
                           "worst_regions":[{"name":region["name"],"failures":region["failures"]}
                                            for region in row["worst_regions"] if region["failures"]]}
        audits.append({"size":size, "fully_framed":report["fully_framed"], "view_quality":views,
                       "exact_pixels_identical":report["exact_pixels_identical"],
                       "changed_pixels":{v:row["changed_pixel_count"] for v,row in report["views"].items()}})
    return audits


def prune(plan, budget, protect, pixels, refit_colors=False, *, return_candidate=False, reference_card=None):
    """Return an accepted plan's parts; unverified reductions require explicit candidate access."""
    parts = plan["parts"]
    baseline = build({"name":plan["name"],"parts":parts},[])
    initial = budget_report(parts,budget)
    before = baseline if reference_card is None else reference_card
    for token in protect:
        check(any(token and token in p["name"] for p in parts),f"No part matches --keep {token!r}")
    summary = {"source_parts":len(parts), "source_estimate":initial["estimate"],
               "selection_front_metrics_reference":"input_plan",
               "appearance_reference":"input_plan" if reference_card is None else "approved_native_card",
               "reserve":initial["reserve"], "limit":initial["limit"]}
    if initial["within_limit"]:
        metrics = dict(summary,status="accepted",basis="unchanged_native_geometry",
                                 kept=len(parts),removed=0,candidate_estimate=initial["estimate"],
                                 silhouette_iou=1.0,front_exact_color_fraction=1.0,review_flags=[])
        if reference_card is not None:
            audits = checked_appearance(before,baseline,pixels)
            metrics.update(basis="fixed_frame_multiscale_native_pixel_comparison",native_view_checks=audits)
            if not all(a["fully_framed"] and a["exact_pixels_identical"] for a in audits):
                metrics.update(status="candidate_only",review_flags=["visible_change_against_approved_reference"])
                return (list(parts) if return_candidate else None),metrics
        return list(parts), metrics
    colliders = native_parts(baseline)
    locked = [any(token in p["name"] for token in protect)
              or any(token in p["name"].casefold() for token in LINE_NAMES)
              or collider.get("collision") is not False for p,collider in zip(parts,colliders)]
    # Validate the source as layered geometry before any merge can hide an ambiguous face.
    layers(parts,pixels)
    compact, compact_locked = merge_boxes(parts,locked)
    summary["boxes_merged"] = len(parts)-len(compact)
    try:
        candidate, metrics = choose_layers(compact,budget,compact_locked,pixels,refit_colors)
    except BudgetUnmet as exc:
        protected = [p for p,keep in zip(compact,compact_locked) if keep]
        protected_cost = budget_report(protected,budget)["estimate"]
        minimum = protected_cost if protected else min(row["unit_rate"] for row in initial["rows"])
        return None,dict(summary,status="budget_unmet",reason=str(exc),protected_parts=len(protected),
                         protected_estimate=protected_cost,minimum_nonempty_with_reserve=minimum+initial["reserve"])
    price = budget_report(candidate,budget)
    check(price["within_limit"], "Rounded candidate exceeds budget")
    model = build({"name":plan["name"],"parts":candidate},[])
    audits = checked_appearance(before,model,pixels)
    passed = all(a["fully_framed"] and a["exact_pixels_identical"] for a in audits)
    metrics.update(summary, status="accepted" if passed else "candidate_only", kept=len(candidate),
                   removed=len(parts)-len(candidate), candidate_estimate=price["estimate"],
                   basis="fixed_frame_multiscale_native_pixel_comparison", native_view_checks=audits)
    if not passed:
        metrics["review_flags"] = [*metrics.get("review_flags",[]),"visible_change_in_native_views"]
    return (candidate if passed or return_candidate else None),metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    parser.add_argument("--output",type=Path,required=True,help="New plan written only if budget and appearance pass")
    parser.add_argument("--candidate-output",type=Path,help="Optional separate path for a budget-fitting draft with visible changes")
    parser.add_argument("--report",type=Path,help="Optional JSON report, including status on unsuccessful reductions")
    parser.add_argument("--reference-card",type=Path,help="Optional approved native card for comparison, even if the input already fits the budget")
    parser.add_argument("--limit",type=float,required=True)
    parser.add_argument("--name",required=True)
    parser.add_argument("--keep",action="append",default=[],help="Keep every part containing this literal name fragment; repeatable")
    parser.add_argument("--pixels",type=int,default=300)
    parser.add_argument("--refit-colors",action="store_true",help="Allow retained unprotected shapes to use a better matched visible color from the original card")
    args = parser.parse_args()
    try:
        check(48<=args.pixels<=768,"Use a comparison grid of 48–768 pixels")
        outputs = [path.resolve() for path in (args.output,args.candidate_output,args.report) if path]
        inputs = {path.resolve() for path in (args.plan,args.reference_card) if path}
        check(len(outputs)==len(set(outputs)) and not inputs.intersection(outputs),
              "Use separate paths for the source, accepted plan, candidate and report")
        check(all(not path.exists() for path in outputs),"Choose new output paths; a previous result already exists")
        plan = read_json(args.plan)
        budget = dict(plan.get("budget",{}),limit=args.limit)
        parts,metrics = prune(plan,budget,args.keep,args.pixels,args.refit_colors,
                              return_candidate=args.candidate_output is not None,
                              reference_card=read_json(args.reference_card) if args.reference_card else None)
        status = metrics["status"]
        target = args.output if status=="accepted" else args.candidate_output if status=="candidate_only" else None
        if target and parts is not None:
            result = {"name":args.name,"budget":budget,"parts":parts}
            write_new(target,json.dumps(result,ensure_ascii=False,indent=2).encode("utf8"))
        if args.report:
            write_new(args.report,json.dumps(metrics,ensure_ascii=False,indent=2).encode("utf8"))
        print(json.dumps(metrics,ensure_ascii=False))
        return {"accepted":0,"budget_unmet":2,"candidate_only":3}[status]
    except (OSError,ValueError,KeyError,TypeError) as exc:
        parser.exit(1,f"Flat plan: {exc}\n")


if __name__=="__main__":
    sys.exit(main())
