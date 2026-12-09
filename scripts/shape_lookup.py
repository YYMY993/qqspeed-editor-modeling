"""Look up measured menu shapes offline or query the installed client's assets and donors. Read only."""
import argparse
import json
from pathlib import Path
import sys

from local_group import check, read_json, validate_data
from menu_measurements import lookup_menu
from native_card import BUNDLED_SOURCES, check_static_sample
from shape_support import PREVIEW_MESHES, APPROXIMATE_MESHES

CONFIG_PATH = Path("Data_Speed/SpeedProto/ProtoDatas/Configs/Aurora3DEditor/aurora3d_item_config.json")
ALIASES = {"UGC_Base_004": {"半球体"}}


def configuration(location):
    path = location/CONFIG_PATH if location.is_dir() else location
    payload = read_json(path)
    check(isinstance(payload, list), "Expected the runtime configuration array")
    groups = [block["Aurora3dItemConfig"] for block in payload
              if isinstance(block, dict) and "Aurora3dItemConfig" in block]
    check(len(groups) == 1 and isinstance(groups[0], list), "Missing or ambiguous Aurora3dItemConfig table")
    rows = [r for r in groups[0] if (r.get("primary_category"), r.get("secondary_category")) == (1, 1)]
    check(rows and all(isinstance(r.get("name"), str) and isinstance(r.get("display_name"), str) for r in rows),
          "Missing or incompatible basic-shape category (1, 1)")
    return rows


def is_static_shape(row):
    tags = {tag.strip().casefold() for tag in row.get("tags", "").split(",")}
    return {"basicshapes", "ugc", "static"}.issubset(tags)


def scan_library(account, wanted):
    check(account.is_dir() and account.name.isdecimal() and account.parent.name.casefold() == "componentlibrary",
          "--library expects one verified numeric account directory under Saved/ComponentLibrary")
    hits = {key: {"exported_cards": 0, "first_export": None, "usable_static_cards": 0, "first_donor": None} for key in wanted}
    read_count = 0
    skipped = 0
    for card in sorted(account.iterdir(), key=lambda p: p.name):
        if not card.is_dir() or not card.name.isdecimal():
            continue
        try:
            data = read_json(card/"component.json")
            check(data.get("$format") == "AuroraComponentLibraryEntry" and
                  data["spawn"].get("$format") == "AuroraSpawnData", "Unknown library format")
            # The builder uses the first occurrence of a template within each donor card.
            first = {}
            for item in data["spawn"]["Items"]:
                code = item.get("$template")
                if code in wanted:
                    first.setdefault(code, item)
            usable = set()
            if first:
                try:
                    validate_data(data)
                except (ValueError, KeyError, TypeError, AttributeError):
                    nodes = {}
                else:
                    nodes = {v["$uid"]: v for v in data["component"]["Items"]}
                for code, item in first.items():
                    obj = nodes.get(item.get("$uid"))
                    if obj is None:
                        continue
                    try:
                        check_static_sample(item, obj)
                    except ValueError:
                        continue
                    if any(n["$type"] == "AuMeshComponent" for n in obj["Components"]):
                        usable.add(code)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            skipped += 1
            continue
        read_count += 1
        for code in first:
            hits[code]["exported_cards"] += 1
            if hits[code]["first_export"] is None:
                hits[code]["first_export"] = f"{card.name}/component.json"
            if code in usable:
                hits[code]["usable_static_cards"] += 1
                if hits[code]["first_donor"] is None:
                    hits[code]["first_donor"] = f"{card.name}/component.json"
    return hits, {"cards_read": read_count, "cards_skipped": skipped}


def lookup(location, name=None, template=None, library=None, include_other=False):
    rows = configuration(location)
    candidates = [r for r in rows if is_static_shape(r) or include_other]
    if name is not None:
        candidates = [r for r in candidates if name == r["display_name"] or name in ALIASES.get(r["name"], ())]
    if template is not None:
        candidates = [r for r in candidates if r["name"].casefold() == template.casefold()]
    wanted = {r["name"] for r in candidates}
    bundled = {s.get("$template") for path in BUNDLED_SOURCES for s in read_json(path)["spawn"]["Items"]}
    hits, report = ({}, None) if library is None else scan_library(library, wanted)
    matches = []
    for r in candidates:
        code = r["name"]
        matches.append({
            "name": r["display_name"], "template": code, "config_id": r.get("id"),
            "ugc_static_shape": is_static_shape(r), "config_weight": r.get("weight"),
            "bundled_donor": code in bundled, "local_export": hits.get(code),
            "offline_preview_mesh": code in PREVIEW_MESHES,
            "optional_approximate_mesh": code in APPROXIMATE_MESHES,
        })
    return {"category_rows": len(rows), "ugc_static_shapes": sum(is_static_shape(r) for r in rows),
            "library_scan": report, "matches": matches}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("config", nargs="?", type=Path, help="Client installation root or local aurora3d_item_config.json")
    cli.add_argument("--menu", action="store_true", help="Query bundled live menu measurements without an installed client")
    selector = cli.add_mutually_exclusive_group()
    selector.add_argument("--name", help="Display name; returns all namesakes. Menu mode also accepts a name prefix")
    selector.add_argument("--template", help="Exact template ID (case-insensitive)")
    selector.add_argument("--index", type=int, help="Menu position (requires --menu)")
    cli.add_argument("--library", type=Path, help="Optional verified local account directory; never scanned by default")
    cli.add_argument("--include-other", action="store_true", help="Also show category rows without basicshapes,ugc,static tags")
    args = cli.parse_args()
    try:
        if args.menu:
            if args.config or args.template or args.library or args.include_other:
                cli.error("--menu accepts --name or --index and does not take a client configuration")
            result = lookup_menu(args.name, args.index)
        else:
            if args.config is None or args.index is not None:
                cli.error("supply a client configuration, or use --menu with optional --name/--index")
            result = lookup(args.config, args.name, args.template, args.library, args.include_other)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        cli.exit(1, f"Shape lookup failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["matches"] else 2


if __name__ == "__main__":
    sys.exit(main())
