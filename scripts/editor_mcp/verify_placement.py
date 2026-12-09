"""Replay cropped editor evidence and exercise placement with all Windows input mocked."""
import io
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageDraw

import placement as p

FIXTURES=Path(__file__).with_name("fixtures")


def check_blocked(call,reason):
    try:
        call()
    except p.Unavailable as error:
        assert reason in str(error),(reason,error)
    else:
        raise AssertionError(reason)


def replay(evidence):
    before=Image.new("RGB",(1869,1254),(171,199,201))
    with Image.open(evidence/"basic-shapes-cards-01-33.png") as tiles:
        before.paste(tiles,(1458,0))
    with Image.open(FIXTURES/"zero-budget.png") as empty:
        before.paste(empty,(1275,0))
    assert p.map_budget(before)["used"]==0
    tiles=p.visible_tiles(np.asarray(before))
    assert len(tiles)==33 and p.tile_label(np.asarray(before),tiles[0])[0]=="立方体"
    larger=before.resize((2336,1568))
    assert p.map_budget(larger)["used"]==0 and len(p.visible_tiles(np.asarray(larger)))==33
    check_blocked(lambda:p.match_tile(np.asarray(before),tiles,"圆柱体",None),"cylinder_variants")
    with patch.object(p,"tile_label",return_value=("同名",.99)):
        check_blocked(lambda:p.match_tile(np.asarray(before),tiles,"同名",None),"duplicate_visible")
        assert p.match_tile(np.asarray(before),tiles,"同名",tiles[7].center)==(tiles[7],True)
    with patch.object(p,"tile_label",return_value=("限额",.99)):
        assert p.match_tile(np.asarray(before),tiles,"限额精细版",tiles[0].center)==(tiles[0],False)
        check_blocked(lambda:p.match_tile(np.asarray(before),tiles,"限额精细版",None),"not_visible")
    title_crop=Image.new("RGB",(173,85),(184,184,184))
    with Image.open(FIXTURES/"hover-title.png") as title:
        title_crop.paste(title,(0,0))
    title_card=p.Tile(48,21,89)
    assert p.hover_title(np.asarray(title_crop),title_card,"银魂道具·温泉生活合组")
    assert not p.hover_title(np.asarray(title_crop),title_card,"银魂道具·温泉生活")
    check_blocked(lambda:p.landing(np.asarray(before),tiles,None,20),"nonempty_map")
    check_blocked(lambda:p.landing(np.asarray(before),tiles,(30,30),0),"outside_central")

    # Crops retain original UI pixels. Cache duplicate image content across the 50 captures.
    with ZipFile(evidence/"basic-shapes-live-panels.zip") as archive:
        cache={}
        for i in range(1,51):
            raw=archive.read(f"{i:02}-unit-budget.png")
            if raw not in cache:
                test=Image.new("RGB",(1869,1000),(171,199,201))
                test.paste(Image.open(io.BytesIO(raw)),(1370,0))
                cache[raw]=p.map_budget(test)["used"]
            expected=10 if i==47 else 40 if i==25 else 30 if i in (3,4,5,6,29,33,34,42,43) else 20
            assert cache[raw]==expected,(i,cache[raw],expected)
        frame=Image.new("RGB",(1869,1000),(171,199,201))
        frame.paste(Image.open(io.BytesIO(archive.read("01-unit-panel.webp"))),(1528,0))
        frame.paste(Image.open(io.BytesIO(archive.read("01-unit-budget.png"))),(1370,0))
    # A synthetic outline supplies selection evidence. Position and field values are real.
    ImageDraw.Draw(frame).rectangle((650,370,820,570),outline=(255,128,0),width=2)
    panel=p.read_frame(frame)
    assert (panel.title,len(panel.values),panel.cost)==("立方体",12,20)
    group=Image.new("RGB",(1880,1090),(171,199,201))
    with Image.open(FIXTURES/"group-precision.png") as grouped:
        group.paste(grouped,(1428,0))
    ImageDraw.Draw(group).rectangle((650,370,820,570),outline=(0,244,0),width=2)
    group_panel=p.read_frame(group)
    assert (group_panel.kind,group_panel.title,len(group_panel.values),group_panel.cost)==(
        "group_precision","组件",9,64690)
    assert group_panel.outline

    base=p.map_budget(before)
    after=p.map_budget(frame)
    marks=p.selected_marks(frame)
    assert p.result_for("其他卡",base,after,20,set(),marks,panel)["status"]=="uncertain"
    assert p.result_for("立方体",base,after,30,set(),marks,panel)["status"]=="uncertain"
    assert p.result_for("立方体",base,after,None,set(),marks,None)["status"]=="uncertain"
    assert p.result_for("立方体",base,after,20,set(),set(),None)["status"]=="uncertain"
    assert p.result_for("街区",base,{"used":64690,"limit":300000},None,set(),{"green"},group_panel)["status"]=="verified"
    assert p.result_for("街区",base,after,None,set(),marks,group_panel)["status"]=="uncertain"
    print("PASS 50 real HUD crops, exact visible labels, grid scaling, landing rules, 9/12 fields and mismatches")

    # All window calls that could touch the desktop are replaced. Capture returns only these fixtures.
    state=p.Placement()
    win=p.window.Window(1,1,(0,0,*before.size),8192,8192)
    with (patch.object(p.window,"locate",return_value=win),patch.object(p.window,"foreground",return_value=True),
          patch.object(p.window,"capture") as capture,patch.object(p.window,"check_point",side_effect=lambda w,xy:xy),
          patch.object(p.card_drag.win32api,"SetCursorPos"),patch.object(p.card_drag.gui,"GetCursorPos",return_value=tiles[0].center),
          patch.object(p.time,"sleep"),patch.object(p.card_drag,"guarded_drag") as perform):
        capture.return_value=(before,"foreground")
        # Source hint is optional. Find this card through the full grid once.
        prep=state.prepare("立方体",None,None,20)
        sent=[]
        def inject(win,ref,start,end,fresh,spend,check):
            fresh()
            check(before)
            spend()
            sent.append(start)
        perform.side_effect=inject
        capture.return_value=(frame,"foreground")
        receipt=state.place(prep["observation"])
        assert receipt["status"]=="verified" and receipt["map_delta"]==20 and len(sent)==1,receipt
        check_blocked(lambda:state.place(prep["observation"]),"missing_or_spent")
        capture.return_value=(before,"foreground")
        prep=state.prepare("立方体",tiles[0].center,(780,810),20)
        def interrupted(*args):
            args[5]()
            raise RuntimeError("fixture_interrupted_after_mouse_down")
        perform.side_effect=interrupted
        interrupted_receipt=state.place(prep["observation"])
        assert interrupted_receipt["status"]=="uncertain" and interrupted_receipt["map_after"]==0
        check_blocked(lambda:state.place(prep["observation"]),"missing_or_spent")
        prep=state.prepare("立方体",tiles[0].center,(780,810),20)
        def changed(*args):
            modified=before.copy()
            x,y,right,bottom=base["rect"]
            ImageDraw.Draw(modified).rectangle((x+24,y+3,right-25,bottom-4),fill="black")
            args[6](modified)
        perform.side_effect=changed
        assert state.place(prep["observation"])["status"]=="blocked"
        prep=state.prepare("立方体",tiles[0].center,(780,810),20)
        with patch.object(p.time,"monotonic",return_value=state.pending[1]+1):
            assert state.place(prep["observation"])["status"]=="blocked"
    print("PASS one named drag, independent readback, expiry, changed baseline, interruption, no duplicate")


if __name__=="__main__":
    replay(Path(__file__).resolve().parents[2]/"references/evidence")
