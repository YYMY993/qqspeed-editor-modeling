"""Compare native cards in shared cameras, or already registered images with subject masks."""
import argparse
import hashlib
import json
import math
import tempfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from local_group import check, read_json
from native_preview import CAMERAS, geometry, render, unit, visible_items


# Starting points for visual screening. A project can override any entry in a JSON file.
DEFAULT_THRESHOLDS = {
    "min_iou": .985, "max_mean_delta_e": 1.8, "max_changed_color_fraction": .035,
    "min_line_match": .94, "min_color_edge_match": .93,
    "local_min_iou": .93, "local_max_mean_delta_e": 4.0, "local_max_changed_color_fraction": .10,
    "local_min_line_match": .84, "local_min_color_edge_match": .83,
    "dark_L": 36., "edge_delta_e": 12., "visible_delta_e": 5.,
}
FEATURES = ("outer_dark", "inner_dark", "color_edges")


@dataclass
class Surface:
    rgb: np.ndarray                 # display appearance, including offline lighting
    material: np.ndarray            # unlit base color for native geometry
    mask: np.ndarray                # geometric coverage, independent of object color


def settings(overrides):
    values = DEFAULT_THRESHOLDS.copy()
    for name, value in (overrides or {}).items():
        check(name in values and type(value) in (int, float) and math.isfinite(value) and value >= 0,
              f"Invalid threshold {name}")
        if any(t in name for t in ("iou", "fraction", "match")):
            check(value <= 1, f"{name} must be in [0,1]")
        values[name] = value
    return values


def lab(rgb):
    """8-bit display sRGB to CIELAB, D65."""
    c = rgb.astype(np.float32) / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    matrix = np.asarray([[.4124564, .3575761, .1804375], [.2126729, .7151522, .0721750],
                         [.0193339, .1191920, .9503041]], dtype=np.float32)
    xyz = (c @ matrix.T) / np.array([.95047, 1, 1.08883], dtype=np.float32)
    f = np.where(xyz > (6/29)**3, np.cbrt(xyz), xyz/(3*(6/29)**2) + 4/29)
    return np.stack((116*f[...,1]-16, 500*(f[...,0]-f[...,1]), 200*(f[...,1]-f[...,2])), axis=-1)


def spread(mask, radius, outside=False):
    """Square neighborhood in image pixels. Separate passes avoid a large 2-D kernel."""
    h, w = mask.shape
    rows = np.pad(mask, ((radius,radius),(0,0)), constant_values=outside)
    expanded = np.logical_or.reduce([rows[i:i+h] for i in range(2*radius+1)])
    cols = np.pad(expanded, ((0,0),(radius,radius)), constant_values=outside)
    return np.logical_or.reduce([cols[:,i:i+w] for i in range(2*radius+1)])


def feature_masks(colors, mask, config, band):
    # Only two subject pixels can form an interior material boundary.
    edges = np.zeros_like(mask)
    darker_side = np.zeros_like(mask)
    for axis in (0,1):
        first = (slice(None,-1),slice(None)) if axis == 0 else (slice(None),slice(None,-1))
        second = (slice(1,None),slice(None)) if axis == 0 else (slice(None),slice(1,None))
        delta = colors[first] - colors[second]
        change = mask[first] & mask[second] & (np.sum(delta*delta, axis=-1) >= config["edge_delta_e"]**2)
        edges[first] |= change
        edges[second] |= change
        darker_side[first] |= change & (delta[...,0] < -5)
        darker_side[second] |= change & (delta[...,0] > 5)
    rim = mask & spread(~mask, band, outside=True)
    dark = mask & (colors[...,0] <= config["dark_L"])
    outer = dark & rim
    # Retain the adjacent dark part of a thick exterior stroke in its own category.
    for _ in range(2*band):
        outer = dark & spread(outer,1)
    return {"outer_dark":outer, "inner_dark":dark & ~outer & spread(darker_side,band),
            "color_edges": edges}


def bbox(mask):
    ys, xs = np.where(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max())+1, int(ys.max())+1)


def region_boxes(shape, obj_box, named):
    h, w = shape
    out = []
    for name, coords in (named or {}).items():
        check(isinstance(name,str) and name and isinstance(coords,(list,tuple)) and len(coords)==4 and
              all(type(x) in (int,float) and math.isfinite(x) and 0<=x<=1 for x in coords),
              "Use named normalized [left,top,right,bottom] regions")
        x0,y0,x1,y1 = coords
        check(x0<x1 and y0<y1, f"Empty region {name}")
        out.append((name, (math.floor(x0*w),math.floor(y0*h),math.ceil(x1*w),math.ceil(y1*h)), True))
    left, top, right, bottom = obj_box
    # A 4x4 subject-relative grid plus overlapping tiles catches losses on a grid seam.
    for divisions, shift in ((4,0.),(4,.5)):
        extent = 4 if shift == 0 else 3
        for row in range(extent):
            for col in range(extent):
                x = (col+shift)/divisions
                y = (row+shift)/divisions
                box = (left+math.floor(x*(right-left)), top+math.floor(y*(bottom-top)),
                       left+math.ceil((x+.25)*(right-left)), top+math.ceil((y+.25)*(bottom-top)))
                out.append((f"grid-{shift:g}-{row+1}-{col+1}",box,False))
    return out


def summarize(box, base, cand, distances, visible_distances, overlap, union, matched, exact, config, local=False):
    x0,y0,x1,y1 = box
    roi = np.s_[y0:y1,x0:x1]
    covered = int(union[roi].sum())
    common = overlap[roi]
    both = int(common.sum())
    result = {
        "box_xyxy":list(box), "subject_pixels":covered, "overlap_pixels":both,
        "silhouette_iou": both/covered if covered else None,
        "mean_delta_e":float(distances[roi][common].mean()) if both else None,
        "changed_color_fraction":float((distances[roi][common]>=config["visible_delta_e"]).mean()) if both else None,
        "visible_mean_delta_e":float(visible_distances[roi][common].mean()) if both else None,
        "visible_changed_color_fraction":float((visible_distances[roi][common]>=config["visible_delta_e"]).mean()) if both else None,
        "changed_pixel_count":int(exact[roi].sum()),
    }
    prefix = "local_" if local else ""
    deficits = []
    def threshold(label, val, key, minimum):
        if val is not None:
            limit = config[prefix+key]
            if (val < limit if minimum else val > limit):
                gap = limit-val if minimum else val-limit
                deficits.append((label,float(gap/max(.01,1-limit if minimum else limit))))
    threshold("silhouette_iou",result["silhouette_iou"],"min_iou",True)
    threshold("mean_delta_e",result["mean_delta_e"],"max_mean_delta_e",False)
    threshold("changed_color_fraction",result["changed_color_fraction"],"max_changed_color_fraction",False)
    threshold("visible_mean_delta_e",result["visible_mean_delta_e"],"max_mean_delta_e",False)
    threshold("visible_changed_color_fraction",result["visible_changed_color_fraction"],"max_changed_color_fraction",False)
    for key in FEATURES:
        old_count = int(base[key][roi].sum())
        new_count = int(cand[key][roi].sum())
        old_hit, new_hit = matched[key]
        missing = old_count-int(old_hit[roi].sum())
        added = new_count-int(new_hit[roi].sum())
        recall = 1-missing/old_count if old_count else None
        precision = 1-added/new_count if new_count else None
        result[key] = {"baseline_pixels":old_count,"candidate_pixels":new_count,
                       "missing_pixels":missing,"added_pixels":added,"recall":recall,"precision":precision}
        limit = "min_color_edge_match" if key=="color_edges" else "min_line_match"
        # A reference with no dark outline imposes no dark-outline recall demand.
        if old_count>=4:
            threshold(key+".recall",recall,limit,True)
        if new_count>=4:
            threshold(key+".precision",precision,limit,True)
    result["failures"] = [label for label,_ in deficits]
    result["severity"] = max((value for _,value in deficits), default=0.)
    return result


def metric_view(a, b, named, config, with_diff=True):
    union = a.mask | b.mask
    overlap = a.mask & b.mask
    check(union.any(), "Neither image contains a visible masked subject")
    base_lab = lab(a.material)
    cand_lab = base_lab if a is b else lab(b.material)
    distance = np.linalg.norm(base_lab-cand_lab, axis=-1)
    visible_distance = distance if a is b else np.linalg.norm(lab(a.rgb)-lab(b.rgb),axis=-1)
    exact = ((a.mask^b.mask) | (overlap & ((a.rgb!=b.rgb).any(-1) | (a.material!=b.material).any(-1))))
    size = min(union.shape)
    tolerance = max(1,round(size/640))
    band = max(2,round(size/220))
    base = feature_masks(base_lab,a.mask,config,band)
    cand = base if a is b else feature_masks(cand_lab,b.mask,config,band)
    matched = {k:(base[k]&spread(cand[k],tolerance),cand[k]&spread(base[k],tolerance)) for k in FEATURES}
    obj_box = bbox(union)
    def stats(box, local=False):
        return summarize(box,base,cand,distance,visible_distance,overlap,union,matched,exact,config,local)
    overall = stats(obj_box)
    regions = []
    protected = []
    for name, box, is_named in region_boxes(union.shape,obj_box,named):
        result = stats(box,True)
        if is_named and not result["subject_pixels"]:
            result["failures"].append("empty_named_region")
            result["severity"] = 1.
        result["name"]=name
        if is_named:
            protected.append(result)
        elif result["subject_pixels"]>=4:
            regions.append(result)
    regions.sort(key=lambda r:(r["severity"], r["changed_pixel_count"]/max(1,r["subject_pixels"])),reverse=True)
    worst = regions[:4]
    report={"global":overall,"worst_regions":worst,"named_regions":protected,
            "tested_grid_regions":len(regions),"changed_pixel_count":overall["changed_pixel_count"],
            "match_tolerance_px":tolerance,"dark_edge_band_px":band,
            "pass_screening":not (overall["failures"] or any(r["failures"] for r in [*regions,*protected]))}
    if not with_diff:
        return report,None
    differences = np.zeros((*union.shape,3),dtype=np.uint8)
    differences[:] = (233,234,231)
    differences[union]=(191,193,191)
    differences[overlap & (visible_distance>=config["visible_delta_e"])]=(173,112,198)
    differences[overlap & (distance>=config["visible_delta_e"])]=(247,204,73)
    differences[a.mask&~b.mask]=(49,126,215)
    differences[b.mask&~a.mask]=(226,103,44)
    for key in ("inner_dark","outer_dark"):
        differences[base[key]&~matched[key][0]]=(31,80,173)
        differences[cand[key]&~matched[key][1]]=(212,59,40)
    return report,Image.fromarray(differences)


def sheet(pictures, rows, width, label):
    panel = Image.new("RGB",(width*3,len(rows)*(width+21)+24),"#f1f1ed")
    draw = ImageDraw.Draw(panel)
    draw.text((5,4),label,fill="#222222")
    for i,(box,section) in enumerate(rows):
        y=24+i*(width+21)
        for col,(heading,pic) in enumerate(zip(("Baseline","Candidate","Difference"),pictures)):
            draw.text((col*width+6,y+2),heading+"  "+section,fill="#252525")
            cut=pic.crop(box)
            factor=min((width-6)/cut.width,(width-6)/cut.height)
            cut=cut.resize((max(1,round(cut.width*factor)),max(1,round(cut.height*factor))),
                           Image.Resampling.NEAREST)
            panel.paste(cut,(col*width+(width-cut.width)//2,y+20+(width-cut.height)//2))
    return panel


def compare_view(a,b,named,config,images,view,title):
    report,diff=metric_view(a,b,named,config,with_diff=images is not None)
    if images is not None:
        pics=[Image.fromarray(a.rgb),Image.fromarray(b.rgb),diff]
        h,w=a.mask.shape
        images[view+"-overview.png"]=sheet(pics,[((0,0,w,h),"")],min(max(w,h),560),title)
        # Keep every named region. The report maps focus numbers to the user's names.
        crop_rows=[(r["box_xyxy"],"focus "+str(i+1)) for i,r in enumerate(report["named_regions"])]
        crop_rows.extend((r["box_xyxy"],"local "+str(i+1)) for i,r in enumerate(report["worst_regions"]))
        if crop_rows:
            images[view+"-details.png"]=sheet(pics,crop_rows,180,title)
    return report


def inside_frame(world, baseline_world, view, size):
    toward=unit(np.asarray(CAMERAS[view],dtype=float))
    across=unit(np.cross([0,0,1],toward))
    camera=np.stack([across,-np.cross(toward,across)],axis=1)
    ref=baseline_world.reshape(-1,3)@camera
    lo,hi=ref.min(0),ref.max(0)
    projected=(world.reshape(-1,3)@camera-(lo+hi)/2)*((size-20)/max(float((hi-lo).max()),1e-9))+size/2
    return bool((projected>=0).all() and (projected<=size).all())


def raster(world, colors, view, size, reference):
    ids=np.empty((size,size),dtype=np.int32)
    rgb=np.asarray(render(world,colors,view,size,frame_world=reference,surface_ids=ids))
    mask=ids>=0
    material=np.zeros_like(rgb)
    material[mask]=np.rint(np.clip(colors[ids[mask]],0,1)*255).astype(np.uint8)
    return Surface(rgb,material,mask)


def digest(doc):
    return hashlib.sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":"),
                                     allow_nan=False).encode("utf8")).hexdigest()


def compare_cards(baseline,candidate,*,size=640,views=("front","angle"),font=None,
                  approximate_shapes=False,regions=None,thresholds=None,save_images=True):
    """Return a JSON-compatible report and filename -> PIL image mapping."""
    check(type(size) is int and 64<=size<=2048,"Use a native render size from 64 to 2048")
    views=tuple(views)
    check(views and len(set(views))==len(views) and set(views)<=set(CAMERAS),"Invalid or duplicate views")
    check(set(regions or {})<=set(views),"A named region refers to a view outside this comparison")
    config=settings(thresholds)
    hints=[set(),set()]
    base,bc=geometry(baseline,font,approximate_shapes=approximate_shapes,approximation_ids=hints[0])
    old_digest,new_digest=digest(baseline),digest(candidate)
    same=old_digest==new_digest
    if same:
        new,nc=base,bc
        hints[1].update(hints[0])
    else:
        new,nc=geometry(candidate,font,approximate_shapes=approximate_shapes,approximation_ids=hints[1])
    sub={}
    images={} if save_images else None
    approx=sorted(set.union(*hints))
    native_text=any(s.get("$template")=="Text" for doc in (baseline,candidate)
                    for s in visible_items(doc["spawn"]["Items"]))
    for view in views:
        a=raster(base,bc,view,size,base)
        b=a if same else raster(new,nc,view,size,base)
        title=("Offline native card / "+view+(" / APPROXIMATE SHAPES" if approx else "")+
               (" / TEXT APPROX." if native_text else ""))
        record=compare_view(a,b,(regions or {}).get(view),config,images,view,title)
        record["fully_framed"]=inside_frame(new,base,view,size)
        record["pass_screening"] &= record["fully_framed"]
        sub[view]=record
    return {"mode":"native_fixed_baseline_camera","size":size,"views":sub,"thresholds":config,
            "approximation_templates":{"baseline":sorted(hints[0]),"candidate":sorted(hints[1])},
            "text_layout_approximate":native_text,
            "font_sha256":hashlib.sha256(Path(font).read_bytes()).hexdigest() if native_text else None,
            "document_sha256":{"baseline":old_digest,"candidate":new_digest},
            "fully_framed":all(r["fully_framed"] for r in sub.values()),
            "exact_pixels_identical":all(r["changed_pixel_count"]==0 for r in sub.values()),
            "pass_screening":all(r["pass_screening"] for r in sub.values())},images or {}


def masked_image(image, mask):
    if mask is None:
        check("A" in image.getbands(),"Supply a subject mask or an alpha channel for each image")
        mask=image.getchannel("A")
    check(mask.size==image.size,"Subject mask and image dimensions differ")
    rgb=np.asarray(image.convert("RGB"))
    active=np.asarray(mask.convert("L"))>=128
    display=np.where(active[...,None],rgb,np.array([232,232,225],dtype=np.uint8))
    return Surface(display,rgb,active)


def compare_registered(baseline,candidate,*,masks=(None,None),regions=None,thresholds=None,save_images=True):
    check(baseline.size==candidate.size,"Registered images must already share the same pixel grid")
    config=settings(thresholds)
    images={} if save_images else None
    a,b=masked_image(baseline,masks[0]),masked_image(candidate,masks[1])
    check(set(regions or {})<= {"registered"},"Use the 'registered' key for image regions")
    record=compare_view(a,b,(regions or {}).get("registered"),config,images,"registered","Registered capture")
    return {"mode":"registered_images","size":list(baseline.size),"thresholds":config,
            "views":{"registered":record},"fully_framed":None,
            "exact_pixels_identical":record["changed_pixel_count"]==0,"pass_screening":record["pass_screening"]},images or {}


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline",type=Path)
    cli.add_argument("candidate",type=Path)
    cli.add_argument("--output",type=Path,required=True,help="New directory for report.json and contact sheets")
    cli.add_argument("--size",type=int,default=640)
    cli.add_argument("--views",nargs="+",choices=CAMERAS,default=["front","angle"])
    cli.add_argument("--font",type=Path)
    cli.add_argument("--approximate-shapes",action="store_true")
    cli.add_argument("--images",action="store_true",help="Compare registered image pixels, not cards")
    cli.add_argument("--masks",nargs=2,type=Path,metavar=("OLD","NEW"))
    cli.add_argument("--regions",type=Path,help="JSON: view -> named normalized XYXY rectangles")
    cli.add_argument("--thresholds",type=Path,help="JSON overrides for DEFAULT_THRESHOLDS")
    args=cli.parse_args()
    try:
        check(not args.output.exists(),"Choose a new output directory")
        options={"regions":read_json(args.regions) if args.regions else None,
                 "thresholds":read_json(args.thresholds) if args.thresholds else None}
        inputs=[args.baseline.read_bytes(), args.candidate.read_bytes()]
        if args.images:
            check(not args.approximate_shapes and args.font is None,"Native mesh/font options require cards")
            def load(raw):
                with Image.open(BytesIO(raw)) as im:
                    return im.copy()
            mask_data=[p.read_bytes() for p in args.masks] if args.masks else []
            masks=[load(raw) for raw in mask_data] if mask_data else [None,None]
            report,images=compare_registered(*(load(raw) for raw in inputs),masks=masks,**options)
            if args.masks:
                report["mask_sha256"]=[hashlib.sha256(raw).hexdigest() for raw in mask_data]
        else:
            check(not args.masks,"Use --images for subject masks")
            docs=[json.loads(raw.decode("utf-8-sig")) for raw in inputs]
            report,images=compare_cards(*docs,views=args.views,size=args.size,font=args.font,
                                        approximate_shapes=args.approximate_shapes,**options)
        report["source_sha256"]={key:hashlib.sha256(raw).hexdigest()
                                 for key,raw in zip(("baseline","candidate"),inputs)}
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.output.parent,prefix=".appearance-") as tmp:
            result=Path(tmp)/"result"
            result.mkdir()
            for name,im in images.items():
                im.save(result/name)
            (result/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
            check(not args.output.exists(),"Output appeared during comparison")
            result.rename(args.output)
        print(f"pass_screening={report['pass_screening']} exact_pixels_identical={report['exact_pixels_identical']} {args.output}")
    except (ValueError,OSError,KeyError,TypeError,AttributeError) as error:
        cli.exit(1,f"Comparison unavailable: {error}\n")


if __name__=="__main__":
    main()
