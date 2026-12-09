"""Estimate a plan or exported card using recorded single-piece costs and scoped calibrations."""
import argparse
from collections import Counter
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

from local_group import check, read_json, validate_data
from menu_measurements import lookup_menu


@lru_cache(maxsize=1)
def measured_rates():
    return {row["template"]: row["measured_cost"]
            for row in lookup_menu()["matches"] if row["template"]}


def quantity(value, name, *, positive=False):
    valid = type(value) in (int, float) and math.isfinite(value)
    check(valid and (value > 0 if positive else value >= 0), f"Invalid {name}")
    return value


def collision_scope(part):
    if "collision" not in part:
        return "donor"
    check(type(part["collision"]) is bool, "collision must be true or false")
    return part["collision"]


def calibration(entry):
    check(isinstance(entry, dict) and set(entry) == {"source","count","map_delta","collision"},
          "Rate evidence needs source, count, map_delta and collision")
    check(isinstance(entry["source"], str) and entry["source"].strip(), "Name the measurement source")
    check(type(entry["count"]) is int and entry["count"] > 0, "Calibration count must be a positive integer")
    check(type(entry["collision"]) is bool, "Calibration collision must be the measured setting, true or false")
    return quantity(entry["map_delta"], "map_delta", positive=True) / entry["count"]


def template_collisions(templates):
    settings = {}
    for code, (_, obj) in templates.items():
        for node in obj["Components"]:
            if node["$type"] == "AuCollisionComponent" and type(node.get("bCollisionEnabled")) is bool:
                settings[code] = node["bCollisionEnabled"]
    return settings


def budget_report(parts, budget, *, donor_collisions=None, sources=()):
    check(isinstance(budget, dict) and set(budget) <= {"limit","reserve","unit_estimates","rate_evidence"},
          "Invalid budget fields")
    check("limit" in budget, "Missing budget limit")
    limit = quantity(budget["limit"], "limit")
    reserve = quantity(budget.get("reserve",0), "reserve")
    rates = budget.get("unit_estimates", {})
    evidence = budget.get("rate_evidence", {})
    check(isinstance(rates, dict) and isinstance(evidence, dict), "Expected price and evidence dictionaries")
    defaults = measured_rates()
    counts = Counter((part["template"],collision_scope(part)) for part in parts)
    if donor_collisions is None:
        # Only read donor files for a calibrated template that actually inherits its collider.
        inherited = {code for code, setting in counts if setting == "donor" and code in evidence}
        donor_collisions = {}
        if inherited:
            from native_card import BUNDLED_SOURCES, read_templates
            templates, _ = read_templates([*sources,*BUNDLED_SOURCES],inherited)
            donor_collisions = template_collisions(templates)
    rows = []
    for (code, collision), count in counts.items():
        default = defaults.get(code)
        manual = quantity(rates[code], code, positive=True) if code in rates else None
        entry = evidence.get(code)
        observed = calibration(entry) if entry is not None else None
        effective = donor_collisions.get(code) if collision == "donor" else collision
        if entry is not None and entry["collision"] is effective:
            check(manual is None or math.isclose(manual,observed),
                  f"{code}: declared rate differs from map_delta / count for the supplied calibration")
            rate, source = observed, entry["source"]
        elif default is not None:
            rate, source = default, "measured default single instance (2026-12-03)"
            if manual is not None and entry is None and manual > default:
                rate, source = manual, "explicit planning estimate"
        else:
            check(manual is not None and entry is None, f"{code}: missing unit rate for this collision setting")
            rate, source = manual, "explicit planning estimate"
        rows.append({"template":code, "collision":collision, "count":count, "unit_rate":rate,
                     "effective_collision":effective,
                     "default_single_rate":default, "requested_unit_rate":manual, "source":source,
                     "subtotal":rate*count})
    estimate = math.fsum(row["subtotal"] for row in rows)
    total = estimate+reserve
    return {"rows":rows, "estimate":estimate, "reserve":reserve, "limit":limit,
            "within_limit":total <= limit or math.isclose(total, limit, rel_tol=1e-12, abs_tol=1e-9)}


def native_parts(card):
    validate_data(card)
    objects = {obj["$uid"]:obj for obj in card["component"]["Items"]}
    parts = []
    for instance in card["spawn"]["Items"]:
        if instance["$type"] == "AuGroupItem":
            continue
        part = {"template":instance["$template"]}
        nodes = [node for node in objects[instance["$uid"]]["Components"]
                 if node["$type"] == "AuCollisionComponent"]
        if len(nodes) == 1 and type(nodes[0].get("bCollisionEnabled")) is bool:
            part["collision"] = nodes[0]["bCollisionEnabled"]
        parts.append(part)
    return parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Plan JSON or exported component.json")
    parser.add_argument("--limit", type=float, help="Override the plan limit; required for a bare card")
    parser.add_argument("--budget-file", type=Path, help="Budget object with optional calibration evidence")
    parser.add_argument("--from-card",type=Path,action="append",default=[],help="Same optional donor as native_card.py when auditing a plan")
    args = parser.parse_args()
    try:
        data = read_json(args.file)
        parts = data["parts"] if "parts" in data else native_parts(data)
        budget = dict(read_json(args.budget_file) if args.budget_file else data.get("budget", {}))
        if args.limit is not None:
            budget["limit"] = args.limit
        report = budget_report(parts, budget, sources=args.from_card,
                               donor_collisions=None if "parts" in data else {})
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if report["within_limit"] else 2
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.exit(1, f"Budget error: {exc}\n")


if __name__ == "__main__":
    sys.exit(main())
