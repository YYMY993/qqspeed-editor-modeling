"""Render supported static component.json geometry from disk with orthographic views and a depth buffer."""
import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from local_group import check, validate_data, write_new
from shape_support import (BOX, BALL, CYLINDER, PRISM, HEMISPHERE, DROP, QUARTER_SHELL, ROUND_RINGS,
                           PREVIEW_MESHES, APPROXIMATE_TAPERS, APPROXIMATE_MESHES)

CAMERAS = {"front": (0,-1,0), "angle": (.73,-1,.52), "back": (-.8,1,.4)}


def unit(v):
    return v / np.linalg.norm(v)


def triangles(faces, vertices):
    return np.array([[vertices[f[0]], vertices[f[j]], vertices[f[j+1]]]
                     for f in faces for j in range(1, len(f)-1)], dtype=float)


def revolved_profile(profile):
    """Revolve (z, radius) samples from bottom to top; include the top disk."""
    count = 32
    vertices = [(radius * math.cos(i*math.tau/count), radius * math.sin(i*math.tau/count), z)
                for z, radius in profile for i in range(count)]
    faces = []
    for level in range(len(profile)-1):
        a = level*count
        faces.extend([a+i, a+(i+1)%count, a+count+(i+1)%count, a+count+i] for i in range(count))
    if profile[-1][1] > 0:
        faces.append(list(range(len(vertices)-count, len(vertices))))
    return triangles(faces, vertices)


def round_tube(sweep):
    sections, sides = sweep // 5, 16
    closed = sweep == 360
    rings = sections if closed else sections+1
    vertices = []
    for k in range(rings):
        a = math.radians(sweep*k/sections)
        for j in range(sides):
            b = j*math.tau/sides
            radius = .60 + .10*math.cos(b)
            vertices.append([radius*math.cos(a), radius*math.sin(a), .10*math.sin(b)])
    points = np.array(vertices)
    points -= (points.min(axis=0) + points.max(axis=0))/2
    faces = []
    for k in range(sections):
        start, end = k*sides, ((k+1) % rings)*sides
        faces.extend([start+j, end+j, end+(j+1)%sides, start+(j+1)%sides] for j in range(sides))
    if not closed:
        faces.extend([list(range(sides)), list(reversed(range((rings-1)*sides, rings*sides)))])
    return triangles(faces, points)


@lru_cache(None)
def mesh(template, *, approximate_shapes=False):
    if approximate_shapes and template == QUARTER_SHELL:
        # Menu 24, measured with the three editor poses. The open sector runs +X toward +Y.
        vertices = []
        segments = 24
        for angle in np.linspace(0, math.pi/2, segments+1):
            for radius, z in ((.5,-.5), (.5,.5), (.4675,.5), (.4675,-.5)):
                vertices.append([radius*math.cos(angle)-.25, radius*math.sin(angle)-.25, z])
        last = 4*segments
        faces = [[0,1,2,3], [last+3,last+2,last+1,last]]
        for start in range(0,last,4):
            for j in range(4):
                a = start+j
                b = start+(j+1)%4
                faces.append([a,a+4,b+4,b])
        return triangles(faces,vertices)
    if approximate_shapes and template == HEMISPHERE:
        # Actual default orientation is a bowl with its solid flat face pointing up.
        angles = np.linspace(-math.pi/2, 0, 13)
        return revolved_profile([(.25 + .5*math.sin(a), .5*math.cos(a)) for a in angles])
    if approximate_shapes and template == DROP:
        # Side silhouette samples: normalized height and radius, with a blunt, rounded tip.
        profile = [(0,0), (.035,.52), (.09,.78), (.16,.94), (.24,1), (.32,.98),
                   (.42,.90), (.53,.79), (.65,.66), (.76,.54), (.87,.45), (.95,.34), (1,0)]
        return revolved_profile([((h-.5)*1.128, r*.246) for h,r in profile])
    if approximate_shapes and template in ROUND_RINGS:
        return round_tube(ROUND_RINGS[template])
    if template in APPROXIMATE_TAPERS and approximate_shapes:
        width, depth, height, top_ratio, profile = APPROXIMATE_TAPERS[template]
        if profile == "round":
            ring = [(math.cos(a*math.tau/32), math.sin(a*math.tau/32)) for a in range(32)]
        else:
            ring = [(-1,-1),(1,-1),(1,1),(-1,1)]
        n = len(ring)
        points = [(width*x/2, depth*y/2, -height/2) for x,y in ring]
        faces = [list(reversed(range(n)))]
        if top_ratio:
            points.extend((width*x*top_ratio/2, depth*y*top_ratio/2, height/2) for x,y in ring)
            faces.append(list(range(n,2*n)))
            faces.extend([i,(i+1)%n,n+(i+1)%n,n+i] for i in range(n))
        else:
            points.append((0,0,height/2))
            faces.extend([i,(i+1)%n,n] for i in range(n))
        return triangles(faces,points)
    check(template in PREVIEW_MESHES, f"Unsupported mesh {template} in the selected preview mode")
    if template in (BOX, PRISM):
        ring = [(-.5,-.5),(.5,-.5),(.5,.5),(-.5,.5)] if template == BOX else [
            (-math.sqrt(3)/4,-.25),(math.sqrt(3)/4,-.25),(0,.5)]
        n = len(ring)
        points = [(x,y,z) for z in (-.5,.5) for x,y in ring]
        faces = [list(reversed(range(n))), list(range(n,2*n))]
        faces += [[i,(i+1)%n,n+(i+1)%n,n+i] for i in range(n)]
    else:
        n = 20
        rings = [(-.5,.5),(.5,.5)] if template == CYLINDER else [
            (math.sin(t)/2,math.cos(t)/2) for t in np.linspace(-math.pi/2,math.pi/2,11)]
        points = [(r*math.cos(a*2*math.pi/n),r*math.sin(a*2*math.pi/n),z)
                  for z,r in rings for a in range(n)]
        faces = [[k*n+i,k*n+(i+1)%n,(k+1)*n+(i+1)%n,(k+1)*n+i]
                 for k in range(len(rings)-1) for i in range(n)]
        if template == CYLINDER:
            faces.extend([list(reversed(range(n))),list(range(n,2*n))])
    return triangles(faces, points)


def glyph_shape(node, font_path):
    check(font_path is not None, "Text needs --font with a local font containing the glyphs; layout is approximate")
    check(node.get("BillboardValue",0) == 0 and node.get("AlignmentValue",1) == 1
          and not node.get("MaxWidth") and not node.get("FontPath"), "Unsupported native text layout or custom font")
    font = ImageFont.truetype(str(font_path), 32)
    value = node["Text"]
    check(value and "\n" not in value and "\r" not in value, "Single-line Text only")
    advance = node.get("VerticalSpacingScale",1) if node.get("bVerticalDisplay") else 1
    vertical = bool(node.get("bVerticalDisplay"))
    faces = []
    missing = bytes(font.getmask(chr(0x10FFFF)))
    for i,c in enumerate(value):
        if c.isspace():
            continue
        check(bytes(font.getmask(c)) != missing, f"Preview font lacks glyph {c!r}")
        image = Image.new("L",(32,32))
        ImageDraw.Draw(image).text((16,16), c, font=font, fill=255, anchor="mm", stroke_width=0)
        mask = np.array(image) >= 96
        for row,line in enumerate(mask):
            edges = np.flatnonzero(np.diff(np.r_[0,line,0].astype(int)))
            for x0,x1 in zip(edges[::2],edges[1::2]):
                dx = 0 if vertical else i-(len(value)-1)/2
                dz = ((len(value)-1)/2-i)*advance if vertical else 0
                l,r = x0/32+dx-.5,x1/32+dx-.5
                t,b = .5-row/32+dz,.5-(row+1)/32+dz
                faces.extend([[(l,0,b),(r,0,b),(r,0,t)],[(l,0,b),(r,0,t),(l,0,t)]])
    return np.asarray(faces,dtype=float).reshape(-1,3,3)*node["FontSize"]/48


def rotation(q):
    w,x,y,z = q
    return np.array([[1-2*(y*y+z*z),2*(x*y-w*z),2*(x*z+w*y)],
                     [2*(x*y+w*z),1-2*(x*x+z*z),2*(y*z-w*x)],
                     [2*(x*z-w*y),2*(y*z+w*x),1-2*(x*x+y*y)]])


def apply_frame(vertices, frame):
    values = []
    for key, default in (("Position", [0,0,0]), ("Rotation", [1,0,0,0]), ("Scale", [1,1,1])):
        value = frame.get(key, default)
        check(isinstance(value, list) and len(value) == len(default)
              and all(type(x) in (float, int) and math.isfinite(x) for x in value),
              f"Invalid geometry transform {key}")
        values.append(value)
    offset, quat, scale = values
    check(math.isclose(sum(x*x for x in quat), 1, abs_tol=1e-4), "Invalid geometry rotation")
    # Reversing the winding preserves outward normals under a reflected signed scale.
    if math.prod(scale) < 0:
        vertices = vertices[:, [0,2,1]]
    return (vertices*scale) @ rotation(quat).T + offset


def visible_items(items):
    by_uid = {s["$uid"]: s for s in items}
    children = {child for s in items for child in s.get("Children", [])}
    pending = list(set(by_uid)-children)
    visible = set()
    while pending:
        uid = pending.pop()
        item = by_uid[uid]
        if not item.get("Active", True):
            continue
        check(not item.get("MirrorMask"), "Unknown native MirrorMask on a visible item; verify the mirror in the editor")
        if item["$type"] == "AuGroupItem":
            tr = item["Transform"]
            check(tr["Position"] == [0,0,0] and tr["Scale"] == [1,1,1]
                  and tr["Rotation"] in ([1,0,0,0],[-1,0,0,0]), "Preview requires visible groups at identity")
            pending.extend(item.get("Children", []))
        else:
            visible.add(uid)
    return [s for s in items if s["$uid"] in visible]


def geometry(data,font, *, approximate_shapes=False, approximation_ids=None):
    validate_data(data)
    items = visible_items(data["spawn"]["Items"])
    library = {o["$uid"]:o for o in data["component"]["Items"]}
    supported = PREVIEW_MESHES | {"Text"}
    if approximate_shapes:
        supported = supported.union(APPROXIMATE_MESHES)
    unsupported = Counter(s.get("$template",s["$type"]) for s in items if s.get("$template") not in supported)
    check(not unsupported, f"No verified offline geometry for {dict(unsupported)}. Use a native scene sample.")
    shapes,colors = [], []
    for s in items:
        tr = s["Transform"]
        code = s["$template"]
        obj = library[s["$uid"]]
        visuals = [n for n in obj["Components"] if n["$type"] in ("AuMeshComponent", "AuTextMeshComponent")]
        expected_type = "AuTextMeshComponent" if code == "Text" else "AuMeshComponent"
        check(len(visuals) == 1 and visuals[0]["$type"] == expected_type,
              f"Expected one {expected_type} for {code}; verify composite visuals in the editor")
        node = visuals[0]
        if code == "Text":
            local = glyph_shape(node,font)
            tint = node["TextColor"]
            col = np.array(tint[:3])
            col = np.where(col <= .0031308, col*12.92, 1.055*np.maximum(col,0)**(1/2.4)-.055)
        else:
            resource = node["MeshResourceID"]
            check(resource.lower() == f"asset://assets/basicshapes/{code}/{code}.nif".lower(),
                  f"Different mesh resource for {code}")
            local = mesh(code, approximate_shapes=approximate_shapes)
            tint = s.get("Material",{}).get("TintColor",[1,1,1,1])
            col = np.array(tint[:3])
        check(len(tint) == 4 and math.isclose(tint[3],1), "Preview requires opaque colors")
        if len(local):
            if "LocalTransform" in node and node["$uid"] != obj["RootComponent"]["$ref"]:
                check(isinstance(node["LocalTransform"], dict), "Invalid mesh-local transform")
                local = apply_frame(local, node["LocalTransform"])
            world = apply_frame(local, tr)
            if code in APPROXIMATE_MESHES and approximation_ids is not None:
                approximation_ids.add(code)
            shapes.append(world)
            colors.append(np.broadcast_to(col,(len(world),3)))
    check(bool(shapes), "No visible supported geometry")
    return np.concatenate(shapes), np.concatenate(colors)


def render(world, colors, view, size, *, frame_world=None, surface_ids=None):
    """Optionally identify the visible source triangle per pixel; -1 denotes background."""
    if surface_ids is not None:
        check(isinstance(surface_ids,np.ndarray) and surface_ids.shape == (size,size) and
              np.issubdtype(surface_ids.dtype,np.signedinteger) and
              np.iinfo(surface_ids.dtype).max >= len(world)-1, "Invalid triangle index buffer")
        surface_ids.fill(-1)
    toward = unit(np.array(CAMERAS[view],dtype=float))
    across = unit(np.cross([0,0,1],toward))
    up = np.cross(toward,across)
    camera = np.array([across,-up,toward]).T
    projected = world @ camera
    flat = projected.reshape(-1,3) if frame_world is None else frame_world.reshape(-1,3) @ camera
    lo,hi = flat.min(axis=0),flat.max(axis=0)
    factor = (size-20)/max(max((hi-lo)[:2]),1e-9)
    projected[:,:,:2] = (projected[:,:,:2]-(lo+hi)[:2]/2)*factor+size/2
    depth = np.full((size,size),-np.inf)
    pixels = np.full((size,size,3),(232,232,225),dtype=np.uint8)
    normals = np.cross(world[:,1]-world[:,0],world[:,2]-world[:,0])
    normals /= np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-15)
    light = .73+.27*np.maximum(0,normals @ unit(np.array([-.5,-.7,1.])))
    palette = np.uint8(np.clip(colors*light[:,None]*255,0,255))
    for index,(tri,color) in enumerate(zip(projected,palette)):
        l,t = np.maximum(0,np.floor(tri[:,:2].min(axis=0)).astype(int))
        r,b = np.minimum(size-1,np.ceil(tri[:,:2].max(axis=0)).astype(int))
        if l > r or t > b:
            continue
        (ax,ay,az),(bx,by,bz),(cx,cy,cz) = tri
        denom = (by-cy)*(ax-cx)+(cx-bx)*(ay-cy)
        if abs(denom) < 1e-9:
            continue
        yy,xx = np.ogrid[t:b+1,l:r+1]
        u = ((by-cy)*(xx+.5-cx)+(cx-bx)*(yy+.5-cy))/denom
        v = ((cy-ay)*(xx+.5-cx)+(ax-cx)*(yy+.5-cy))/denom
        w = 1-u-v
        z = u*az+v*bz+w*cz
        plane = depth[t:b+1,l:r+1]
        hit = (u>=-1e-8)&(v>=-1e-8)&(w>=-1e-8)&(z>plane)
        plane[hit] = z[hit]
        pixels[t:b+1,l:r+1][hit] = color
        if surface_ids is not None:
            surface_ids[t:b+1,l:r+1][hit] = index
    return Image.fromarray(pixels)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("component", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--view", choices=CAMERAS, default="angle")
    cli.add_argument("--size", type=int, default=640)
    cli.add_argument("--frame-from", type=Path, help="Use this card's view bounds and pixel scale for all comparison renders")
    cli.add_argument("--font", type=Path, help="For native Text only. Used in offline preview pixels.")
    cli.add_argument("--approximate-shapes", action="store_true",
                     help="Also render marked silhouette approximations for supported tapered, rounded and ring shapes")
    args = cli.parse_args()
    try:
        check(64 <= args.size <= 2048, "Use a size between 64 and 2048")
        check(args.output.suffix.lower() == ".png" and not args.output.exists(), "Choose a new PNG output")
        card_bytes = args.component.read_bytes()
        doc = json.loads(card_bytes.decode("utf-8-sig"))
        used_approximations = set()
        world, colors = geometry(doc,args.font,approximate_shapes=args.approximate_shapes,approximation_ids=used_approximations)
        approximated = sorted(used_approximations)
        meta = PngImagePlugin.PngInfo()
        frame = None
        stamp = hashlib.sha256(card_bytes).hexdigest()
        meta.add_text("ComponentSHA256",stamp)
        meta.add_text("View",args.view)
        if args.frame_from:
            frame_bytes = args.frame_from.read_bytes()
            frame = world if frame_bytes == card_bytes else geometry(json.loads(frame_bytes.decode("utf-8-sig")),
                          args.font,approximate_shapes=args.approximate_shapes)[0]
            meta.add_text("FrameSHA256",hashlib.sha256(frame_bytes).hexdigest())
        if approximated or args.frame_from:
            result = Image.new("RGB",(args.size,args.size),(232,232,225))
            result.paste(render(world,colors,args.view,args.size-16,frame_world=frame),(8,0))
        else:
            result = render(world,colors,args.view,args.size)
        if approximated:
            label = "APPROX." if args.size < 200 else "APPROXIMATE SHAPE GEOMETRY"
            ImageDraw.Draw(result).text((args.size/2,args.size-8),label,anchor="mm",fill=(45,45,45))
            meta.add_text("ApproximateTemplates"," ".join(approximated))
        target = BytesIO()
        result.save(target,format="PNG",pnginfo=meta)
        write_new(args.output,target.getvalue())
        mode = "Offline approximate shape geometry " + ",".join(approximated) if approximated else "Offline native geometry"
        print(f"{mode} {stamp[:12]}, {args.view}, {validate_data(doc)} native parts in source, {args.output}")
    except (ValueError, OSError, KeyError, TypeError, StopIteration) as exc:
        sys.exit(f"Preview unavailable: {exc}")


if __name__ == "__main__":
    main()
