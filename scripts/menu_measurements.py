"""Read the measured menu and its recorded conditions from the portable references."""
from pathlib import Path
import re

from local_group import check

MENU_SOURCE = Path(__file__).resolve().parents[1] / "references" / "basic-shape-measurements.md"
CATALOG = MENU_SOURCE.with_name("basic-shapes.md")


def native_ids():
    """Join by both menu number and exact card name; leave unconfirmed template IDs unset."""
    ids = {}
    for line in CATALOG.read_text(encoding="utf-8-sig").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 5 or not cells[0].isdigit():
            continue
        index, name, suffix = int(cells[0]), cells[1], cells[2].strip("`")
        if suffix == "Text":
            template = "Text"
        elif re.fullmatch(r"\d{3}[a-z]?", suffix):
            template = f"UGC_Base_{suffix}"
        else:
            template = None
        check(index not in ids, f"Duplicate menu index in catalog: {index}")
        ids[index] = (name, template)
    return ids


def dimensions(cell):
    values = [float(axis.strip()) for axis in cell.split("×")]
    check(len(values) == 3 and all(axis > 0 for axis in values), f"Invalid measured dimensions: {cell}")
    return values


def lookup_menu(name=None, index=None):
    source = MENU_SOURCE.read_text(encoding="utf-8-sig")
    introduction, guide = source.split("## 怎样读表", 1)
    conditions, table = guide.split("| 序 | 卡名 | 单件占用 |", 1)
    entries = []
    for line in table.splitlines()[2:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        check(len(cells) == 5, f"Unexpected measurement columns: {line}")
        ordinal, label, cost, unit, stretched = cells
        entries.append({"menu_index": int(ordinal), "name": label, "measured_cost": int(cost),
                        "unit_size_xyz": dimensions(unit), "stretched_size_xyz": dimensions(stretched)})
    check(entries and [r["menu_index"] for r in entries] == list(range(1, len(entries) + 1)),
          "Menu measurement rows are missing, duplicated or out of order")
    ids = native_ids()
    check(set(ids) == {r["menu_index"] for r in entries}, "Menu measurements and catalog differ in coverage")
    for row in entries:
        label, code = ids[row["menu_index"]]
        check(label == row["name"], f"Catalog name mismatch for menu entry {row['menu_index']}")
        row["template"] = code
    matches = entries
    if index is not None:
        matches = [r for r in entries if index == r["menu_index"]]
    elif name is not None:
        query = name.strip()
        check(query, "Empty menu name")
        matches = [r for r in entries if query in (r["name"], r["name"].partition("（")[0])]
        if not matches:
            matches = [r for r in entries if r["name"].startswith(query)]
    return {"source": f"references/{MENU_SOURCE.name}", "menu_entries": len(entries),
            "measurement_context": introduction.strip().split("\n\n")[-1],
            "conditions": [line[2:].replace("**", "") for line in conditions.splitlines() if line.startswith("- ")],
            "matches": matches}
