"""Recognize an editor palette and budget, then verify one guarded card drag."""
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass

import cv2
import numpy as np

import card_drag
import window
from panel import Unavailable, engine, read_frame


def need(ok, reason):
    if not ok:
        raise Unavailable(reason)


def normalized(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def read_line(rgb):
    if rgb.size == 0:
        return "", 0
    enlarged = cv2.resize(rgb, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    result = engine()(cv2.cvtColor(enlarged, cv2.COLOR_RGB2BGR), use_det=False, use_cls=False)
    if result.txts and len(result.txts) == 1:
        return normalized(result.txts[0]), float(result.scores[0])
    return "", 0


def map_budget(image):
    """Locate the turquoise budget icon, adjacent dark number bar and question square."""
    rgb = np.asarray(image.convert("RGB"))
    h,w = rgb.shape[:2]
    left = w//2
    strip = rgb[:min(95,h//10),left:round(.92*w)]
    mask = cv2.inRange(strip,(114,189,187),(130,207,212))
    mask = cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    contours,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    readings = []
    for contour in contours:
        x,y,cw,ch = cv2.boundingRect(contour)
        if not (8 <= ch <= 45 and .66*ch <= cw <= 1.4*ch):
            continue
        x += left+cw
        bar = rgb[y+2:y+ch-1,x:x+11*ch]
        if bar.shape[0] < 4:
            continue
        dark = (bar[:2].max((0,2)) < 125) & (bar[-1].max(1) < 125)
        edges = np.flatnonzero(np.diff(np.r_[False,dark,False].astype(int))).reshape(-1,2)
        if len(edges) < 2:
            continue
        (a,b),(c,d) = edges[:2]
        if not (a <= 2 and 2.6*ch < b < 9*ch and 0 < c-b <= .4*ch and .7*ch < d-c < 1.5*ch):
            continue
        word,score = read_line(rgb[y:y+ch,x:x+b])
        match = re.fullmatch(r"(\d{1,8})/(\d{2,8})",word)
        if match and score >= .90:
            used,limit = map(int,match.groups())
            if used <= limit:
                readings.append({"used":used,"limit":limit,"rect":(x-cw,y,x+int(d),y+ch)})
    need(len(readings)==1,"map_budget_missing_or_ambiguous")
    return readings[0]


@dataclass(frozen=True)
class Tile:
    x: int
    y: int
    side: int

    @property
    def center(self):
        return (self.x+self.side//2,self.y+self.side//2)


def visible_tiles(rgb):
    h,w = rgb.shape[:2]
    left = round(.61*w)
    edge = cv2.Canny(cv2.cvtColor(rgb[:,left:],cv2.COLOR_RGB2GRAY),50,120)
    contours,_ = cv2.findContours(edge,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    squares = set()
    for contour in contours:
        x,y,bw,bh = cv2.boundingRect(contour)
        if 35<=bw<=180 and abs(bw-bh)<=max(3,.045*bw) and cv2.contourArea(contour)>.84*bw*bh:
            squares.add((x+left+bw//2,y+bh//2,bw))
    # Anchor a row of three equally spaced thumbnails. Neighbor rows can have missing borders.
    for x,y,side in sorted(squares,key=lambda item:(item[1],item[0])):
        row = sorted({cx for cx,cy,s in squares if abs(cy-y)<=3 and abs(s-side)<=4})
        middle = next((v for v in row if 1.0*side<v-x<1.18*side),None)
        right = next((v for v in row if middle and abs((v-middle)-(middle-x))<=3),None)
        if right is None:
            continue
        columns = (x,middle,right)
        ys = sorted({cy for cx,cy,s in squares if abs(s-side)<=4 and min(abs(cx-c) for c in columns)<=4})
        row_centers = []
        for cy in ys:
            if not row_centers or cy-row_centers[-1] > side:
                row_centers.append(cy)
        if len(row_centers)<2:
            continue
        return [Tile(cx-side//2,cy-side//2,side) for cy in row_centers for cx in columns
                if cy+.73*side<h]
    raise Unavailable("open_component_palette_with_visible_card_grid")


def tile_label(rgb,tile):
    x,y,s = tile.x,tile.y,tile.side
    return read_line(rgb[y+s-1:y+round(1.23*s),x-2:x+s+2])


def caption_has_margins(rgb,tile):
    x,y,s=tile.x,tile.y,tile.side
    ink=rgb[y+s+3:y+round(1.17*s),x:x+s].min(2)>206
    margin=max(2,round(.03*s))
    return ink.any() and not (ink[:,:margin].any() or ink[:,-margin:].any())


def hover_title(rgb,tile,target):
    x,y,s = tile.x,tile.y,tile.side
    # A hover title is white on a dark strip at the tile's top edge. A previous row's caption is gray.
    x0,x1 = max(0,x-2*s),min(rgb.shape[1],x+3*s)
    y0,y1 = max(0,y-round(.30*s)),min(rgb.shape[0],y+round(.29*s))
    crop = rgb[y0:y1,x0:x1]
    for strip in (crop[:max(1,y-y0-1)],crop):
        dark = (strip.max(2)<98).astype(np.uint8)
        dark = cv2.morphologyEx(dark,cv2.MORPH_CLOSE,np.ones((2,3),np.uint8))
        contours,_ = cv2.findContours(dark,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            bx,by,bw,bh = cv2.boundingRect(c)
            if not (.08*s<bh<.35*s and 1.6*bh<bw and bx+x0<=x+s*.65 and bx+x0+bw>=x+s*.35):
                continue
            word,score = read_line(strip[by:by+bh,bx:bx+bw])
            if score>=.88 and word==target:
                return True
    # A dark toolbar can merge with the tooltip border. Locate the rendered text itself.
    enlarged=cv2.resize(crop,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC)
    result=engine()(cv2.cvtColor(enlarged,cv2.COLOR_RGB2BGR),use_det=True,use_cls=False)
    for word,box,score in zip(result.txts or (),result.boxes if result.boxes is not None else (),result.scores or ()):
        if score<.88 or normalized(word)!=target:
            continue
        lo=np.maximum(np.floor(box.min(0)/2).astype(int),0)
        hi=np.minimum(np.ceil(box.max(0)/2).astype(int)+1,(crop.shape[1],crop.shape[0]))
        cx,cy=(lo+hi)/2
        bg=crop[lo[1]:hi[1],lo[0]:hi[0]]
        if (bg.size and abs(cx+x0-(x+s*.5))<.9*s and cy+y0<y+.2*s and
                (bg.max(2)<98).mean()>.28):
            return True
    return False


def match_tile(rgb,tiles,name,hint):
    if hint is not None:
        tiles = [t for t in tiles if t.x<=hint[0]<t.x+t.side and t.y<=hint[1]<t.y+t.side]
        need(len(tiles)==1,"source_hint_is_not_in_a_visible_thumbnail")
    elif name=="圆柱体":
        raise Unavailable("two_cylinder_variants_supply_source_hint")
    matches,partial = [],[]
    for tile in tiles:
        word,score = tile_label(rgb,tile)
        if word==name and score>=.88:
            matches.append((tile,bool(caption_has_margins(rgb,tile))))
        elif score>=.9 and len(word)>=4 and word in name:
            partial.append(tile)
    if len(matches)>1:
        raise Unavailable("duplicate_visible_card_names_supply_source_hint")
    if not matches and (hint is not None or len(partial)==1):
        if partial and hint is None:
            return partial[0],False
        return tiles[0],False  # Only an exact tooltip after hovering can authorize this candidate.
    need(matches,"full_card_name_not_visible_supply_source_hint_for_hover_title")
    return matches[0]


def landing(rgb,tiles,hint,baseline):
    h,w = rgb.shape[:2]
    left = min(t.x for t in tiles)
    if hint is not None:
        x,y=hint
        need(.13*w<x<left-.1*w and .32*h<y<.87*h,"landing_outside_central_scene")
        return (x,y),"specified"
    need(baseline==0,"nonempty_map_supply_observed_landing_xy")
    # Only nominate a low-detail lower-viewport patch on a zero-budget map.
    options=[]
    for xf in (.43,.49,.36,.55):
        for yf in (.67,.72,.61):
            x,y=round(w*xf),round(h*yf)
            if x>=left-.1*w:
                continue
            r=max(18,w//80)
            patch=rgb[y-r:y+r,x-r:x+r].astype(float)
            variation=float(patch.std((0,1)).mean())
            if variation<3.5 and 65<patch.mean()<244:
                options.append((variation,x,y))
    need(options,"no_clear_landing_supply_observed_landing_xy")
    _,x,y=min(options)
    return (x,y),"low_detail_region_on_zero_budget_map"


def selected_marks(image):
    rgb=np.asarray(image.convert("RGB"))
    h,w=rgb.shape[:2]
    r,g,b=rgb[round(.12*h):round(.86*h),round(.12*w):round(.67*w)].transpose(2,0,1)
    masks={"orange":(r>=245)&(g>=118)&(g<=139)&(b<15),
           "green":(r<55)&(g>=225)&(b<55)}
    found=set()
    for label,mask in masks.items():
        _,_,stats,_=cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        for _,_,width,height,area in stats[1:]:
            long_edge=max(width,height)
            if area>=85 and long_edge>=30 and (area<.30*width*height or min(width,height)<=5):
                found.add(label)
                break
    return found


def result_for(name,base,after,expected,previous_marks,current_marks,panel):
    delta=after["used"]-base["used"]
    title=panel.title if panel else ""
    price=panel.cost if panel else None
    specific=bool(title and title!="组件")
    new_marks=sorted(current_marks-previous_marks)
    selected=bool((panel and panel.outline) or new_marks)
    evidence={"object_type":title or None,"object_cost":price,"panel":panel.kind if panel else None,
              "field_count":len(panel.values) if panel else 0,"new_selection_marks":new_marks,
              "panel_outline":bool(panel and panel.outline)}
    verified=(after["limit"]==base["limit"] and delta>0 and selected and
              (not specific or normalized(title)==name) and (price is None or price==delta) and
              (expected is None or expected==delta) and (expected is not None or price==delta))
    return {"status":"verified" if verified else "uncertain","map_after":after["used"],"map_delta":delta,
            "selection":evidence,"retry":False}


class Placement:
    def __init__(self):
        self.pending=None

    def prepare(self,name,source,drop,expected):
        self.pending=None
        name=normalized(name)
        need(0<len(name)<=120 and (expected is None or expected>0),"invalid_name_or_expected_cost")
        for point in (source,drop):
            need(point is None or (len(point)==2 and all(type(v) is int for v in point)),
                 "client_point_requires_two_integers")
        win=window.locate()
        need(window.foreground(win) and win.own_level>=win.app_level,"foreground_and_matching_privilege_required")
        before,mode=window.capture(win,live=True)
        need(mode=="foreground","foreground_frame_required")
        base=map_budget(before)
        need(expected is None or base["used"]+expected<=base["limit"],"insufficient_map_budget")
        rgb=np.asarray(before.convert("RGB"))
        tiles=visible_tiles(rgb)
        tile,exact=match_tile(rgb,tiles,name,source)
        end,choice=landing(rgb,tiles,drop,base["used"])
        start=tile.center
        point=window.check_point(win,start)
        card_drag.win32api.SetCursorPos(point)
        time.sleep(.55)
        image,mode=window.capture(win,live=True)
        need(mode=="foreground" and window.locate()==win and window.check_point(win,start)==card_drag.gui.GetCursorPos(),
             "window_or_hover_changed")
        now=map_budget(image)
        need(now==base and card_drag.similar(before,image,end),"baseline_or_landing_changed")
        fresh=np.asarray(image.convert("RGB"))
        fresh_tiles=visible_tiles(fresh)
        need(any(abs(t.center[0]-start[0])<=3 and abs(t.center[1]-start[1])<=3 for t in fresh_tiles),
             "palette_layout_changed_during_hover")
        word,score=tile_label(fresh,tile)
        caption=exact and word==name and score>=.88 and caption_has_margins(fresh,tile)
        need(caption or hover_title(fresh,tile,name),"hovered_card_does_not_show_exact_name")
        token=secrets.token_urlsafe(20)
        summary={"card_name":name,"source_xy":start,"landing_xy":end,"landing_basis":choice,
                 "matched_by":"exact_caption" if caption else "exact_hover_title","map_before":base["used"],
                 "map_limit":base["limit"],"expected_delta":expected}
        self.pending=(token,time.monotonic()+90,win,image,tile,end,base,summary,selected_marks(image))
        return dict(summary,status="prepared",observation=token)

    def place(self,token):
        pending,self.pending=self.pending,None
        need(pending and secrets.compare_digest(pending[0],token),"missing_or_spent_drag_observation")
        _,expires,win,reference,tile,end,base,summary,old_marks=pending
        start=tile.center
        def fresh():
            need(time.monotonic()<expires,"drag_observation_expired")
        sent=False
        def spend():
            nonlocal sent
            fresh()
            sent=True
        def unchanged(frame):
            # Exact digits stay inside this rectangle, which also covers the map-limit text.
            x,y,right,bottom=base["rect"]
            height=bottom-y
            box=(x+height,y+1,right-round(1.2*height),bottom-1)
            need(np.array_equal(np.asarray(reference.crop(box)),np.asarray(frame.crop(box))),
                 "budget_changed_before_drop")
            rgb=np.asarray(frame.convert("RGB"))
            if summary["matched_by"]=="exact_hover_title":
                need(hover_title(rgb,tile,summary["card_name"]),"hover_title_changed_before_drop")
            else:
                word,score=tile_label(rgb,tile)
                need(word==summary["card_name"] and score>=.88 and caption_has_margins(rgb,tile),
                     "card_caption_changed_before_drop")
        gesture_error=None
        try:
            fresh()
            need(window.locate()==win and window.foreground(win),"editor_changed_before_drop")
            card_drag.guarded_drag(win,reference,start,end,fresh,spend,unchanged)
        except Exception as exc:
            if not sent:
                return dict(summary,status="blocked",reason=str(exc),map_after=None,map_delta=None,retry=False)
            gesture_error=str(exc)

        latest={"status":"uncertain","map_after":None,"map_delta":None,"retry":False}
        try:
            prior=None
            for _ in range(4):
                time.sleep(.25)
                need(window.locate()==win and window.foreground(win),"editor_changed_after_drop")
                frame,mode=window.capture(win,live=True)
                need(mode=="foreground","fresh_foreground_readback_required")
                try:
                    after=map_budget(frame)
                except Unavailable:
                    continue
                latest.update(map_after=after["used"],map_delta=after["used"]-base["used"])
                if prior!=after or after["used"]==base["used"]:
                    prior=after
                    continue
                try:
                    panel=read_frame(frame)
                except Unavailable:
                    panel=None
                latest=result_for(summary["card_name"],base,after,summary["expected_delta"],old_marks,
                                  selected_marks(frame),panel)
                if latest["status"]=="verified":
                    break
        except Exception as exc:
            latest.update(status="uncertain",reason=str(exc))
        if gesture_error:
            latest.update(status="uncertain",reason=gesture_error)
        if latest["status"]=="uncertain":
            latest.setdefault("reason","inspect_scene_before_any_new_drag")
        return dict(summary,**latest)
