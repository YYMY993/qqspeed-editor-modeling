"""Review a lower-cost revision against the approved card, its gameplay roles and matching visual evidence."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

from local_group import check, read_json, validate_data
from shape_budget import budget_report, native_parts


IDENTITY = {"Position":[0,0,0],"Scale":[1,1,1],"Rotation":[1,0,0,0]}


def canonical(value):
    """Ignore representation-only numeric differences; preserve integer IDs and semantic references."""
    if isinstance(value, dict):
        return {k:canonical(v) for k,v in value.items()}
    if isinstance(value,list):
        return [canonical(v) for v in value]
    if type(value) is float and value.is_integer():
        return int(value)
    return value


def role_signatures(card):
    validate_data(card)
    objects = {obj["$uid"]:obj for obj in card["component"]["Items"]}
    instances = {item["$uid"]:item for item in card["spawn"]["Items"]}
    parents = {child:item for item in instances.values() for child in item.get("Children",[])}
    roles = {}
    def add(role, payload):
        signature = json.dumps(canonical(payload),ensure_ascii=False,sort_keys=True,separators=(",",":"))
        roles.setdefault(role,Counter())[signature] += 1
    for uid,item in instances.items():
        lineage = []
        ancestor = item
        while ancestor is not None:
            frame = ancestor.get("Transform",IDENTITY)
            mirror = ancestor.get("MirrorMask",0)
            if frame != IDENTITY or not ancestor.get("Active",True) or mirror:
                lineage.append([frame,ancestor.get("Active",True),mirror])
            ancestor = parents.get(ancestor["$uid"])
        nodes = objects[uid]["Components"]
        meshes = [n for n in nodes if n["$type"]=="AuMeshComponent"]
        mesh_geometry = [{k:n.get(k) for k in ("MeshResourceID","LocalTransform") if k in n} for n in meshes]
        props = dict(item.get("Properties") or {})
        if not props.get("ComponentLibraryFileName"):
            props.pop("ComponentLibraryFileName",None)
        if props:
            add("properties",[item.get("$template"),lineage,props])
        for node in nodes:
            kind = node["$type"]
            fields = {k:v for k,v in node.items() if k not in ("$uid","$name")}
            if kind=="AuCollisionComponent":
                if node.get("bCollisionEnabled") is not False:
                    add("collision",[item.get("$template"),lineage,mesh_geometry,fields,item.get("MirrorMask",0)])
            elif kind=="AuTextMeshComponent":
                add("text",[lineage,fields])
            elif kind not in ("AuSceneComponent","AuMeshComponent"):
                add("behavior",[item.get("$template"),lineage,fields])
    return roles


def role_changes(old, new):
    left,right = role_signatures(old),role_signatures(new)
    changes = {}
    for role in sorted(left.keys() | right.keys()):
        a,b = left.get(role,Counter()),right.get(role,Counter())
        if a != b:
            changes[role] = {"removed_or_changed":sum((a-b).values()),"added_or_changed":sum((b-a).values())}
    return changes


def decision(baseline, candidate, baseline_cost, candidate_cost, limit, visual, required_views):
    check(bool(required_views),"Name the player views to compare")
    costs = {"baseline":baseline_cost,"candidate":candidate_cost,"limit":limit}
    reasons = []
    if candidate_cost >= baseline_cost:
        reasons.append("no_cost_saving")
    if limit is not None and candidate_cost > limit:
        reasons.append("over_budget")
    changed = role_changes(baseline,candidate)
    if changed:
        reasons.append("gameplay_or_text_changed")
    if visual is None:
        reasons.append("matching_visual_evidence_needed")
    else:
        if not set(required_views).issubset(visual.get("views",{})):
            reasons.append("missing_player_views")
        if visual.get("fully_framed") is not True:
            reasons.append("candidate_not_fully_framed")
        if visual.get("pass_screening") is not True:
            reasons.append("visible_quality_loss_or_unverified_screening")
        if any(visual.get("approximation_templates", {}).values()):
            reasons.append("editor_views_needed_for_approximate_mesh")
    return {"decision":"keep_baseline" if reasons else "inspect_key_features",
            "cost":costs, "saving":baseline_cost-candidate_cost, "reasons":reasons,
            "changed_roles":changed, "checks_cover_views":list(required_views)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline",type=Path)
    cli.add_argument("candidate",type=Path)
    cli.add_argument("--appearance",type=Path,help="Native report from compare_appearance.py comparing these exact card bytes")
    cli.add_argument("--views",nargs="+",choices=("front","angle","back"),default=["front","angle","back"])
    cli.add_argument("--limit",type=float)
    cli.add_argument("--budget-file",type=Path,help="Same price calibration object for both plans")
    cli.add_argument("--map-costs",type=float,nargs=2,metavar=("BASELINE","CANDIDATE"),help="Same-condition map deltas for these two cards")
    cli.add_argument("--cost-source",help="Scene receipt or measurement reference for --map-costs")
    args = cli.parse_args()
    try:
        paths = [args.baseline,args.candidate]
        data = [p.read_bytes() for p in paths]
        cards = [json.loads(blob.decode("utf-8-sig")) for blob in data]
        hashes = dict(zip(("baseline","candidate"),(hashlib.sha256(b).hexdigest() for b in data)))
        config = read_json(args.budget_file) if args.budget_file else {}
        limit = args.limit if args.limit is not None else config.get("limit")
        if limit is not None:
            check(math.isfinite(limit) and limit>=0,"Invalid budget cap")
        if args.map_costs is not None:
            check(args.cost_source and args.cost_source.strip() and all(math.isfinite(n) and n>=0 for n in args.map_costs),
                  "Supply two nonnegative measured costs and --cost-source")
            costs,source = args.map_costs,args.cost_source
        else:
            bills = [budget_report(native_parts(card),dict(config,limit=limit or 0),donor_collisions={}) for card in cards]
            costs = [b["estimate"] for b in bills]
            source = "planning estimates from identical price settings"
        visual = read_json(args.appearance) if args.appearance else None
        if visual is not None:
            check(visual.get("source_sha256")==hashes,"Appearance report refers to different card files")
        report = decision(*cards,*costs,limit,visual,args.views)
        reserve = config.get("reserve",0)
        check(type(reserve) in (int,float) and math.isfinite(reserve) and reserve>=0,"Invalid budget reserve")
        if limit is not None and costs[1]+reserve > limit and "over_budget" not in report["reasons"]:
            report["reasons"].append("reserve_exceeds_budget")
            report["decision"]="keep_baseline"
        report.update(cost_source=source,source_sha256=hashes,reserve=reserve)
        print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
        return 0 if report["decision"]=="inspect_key_features" else 2
    except (OSError,KeyError,TypeError,ValueError) as exc:
        cli.exit(1,f"Optimization review: {exc}\n")


if __name__=="__main__":
    sys.exit(main())
