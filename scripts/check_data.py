#!/usr/bin/env python3
"""
Audit the data layers for internal consistency.

Checks that breakers, fixtures, switches, runs, panels and lan all agree with
each other (every circuit reference points at a real breaker, every breaker is
used, LAN plates are coherent, and so on). Prints the problems grouped by layer
and exits non-zero if there are any.

Run after ANY change to data/ or the QGIS project, and before committing:

    python scripts/check_data.py
    python scripts/check_data.py --data-dir /some/other/data   # e.g. the git index

A breaker whose notes are exactly "empty slot" (case-insensitive) is an empty
slot: it may have no amps/protection and must not be referenced by anything.
Every other breaker needs amps and protection and must be referenced by a
fixture, switch, power run or panel feed.

power_sensors (breakers and panels) is NULL or a comma-separated list of Home
Assistant power entity IDs (sensor.*), one per leg on a 2-pole breaker; a leg
may list an entity's old and new IDs joined by "|" after a rename. Each ID is
used at most once, and an empty slot may not have any.

Author: Jason Antman
Copyright 2026 Jason Antman
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

DATA_DIR: Path = Path(__file__).resolve().parent.parent / "data"

FLOORS: set[str] = {"basement", "1", "2"}
FLOOR_LAYERS: set[str] = {"fixtures", "switches", "runs", "panels", "lan"}
EMPTY_SLOT: str = "empty slot"
TODO_RE: re.Pattern[str] = re.compile(r"\bTODO\b", re.IGNORECASE)
POWER_SENSOR_RE: re.Pattern[str] = re.compile(r"sensor\.[a-z0-9_]+")
FIXTURE_TYPES: set[str] = {"outlet", "light", "junction", "fan", "furnace", "appliance", "equipment"}
# Allowed fixture subtypes per type (exact case); outlets need one, other
# types may only use the listed values or NULL.
FIXTURE_SUBTYPES: dict[str, set[str]] = {
    "outlet": {"duplex", "gfci", "quad", "14-50R"},
    "fan": {"heater"},
}
# Fixture panel_labels are "<Area> <item>[ <qualifier>]", where Area is one of
# these, spelled exactly. The panel label groups each breaker's fixtures by
# area. "Basement" is only for circuits that serve every basement room.
AREAS: list[str] = [
    "Exterior",
    # floor 1
    "Kitchen", "Breakfast room", "Dining room", "Living room", "Office",
    "Laundry room", "Downstairs hall", "Downstairs hall bath", "Downstairs MBR",
    "Downstairs MBR bath", "Stairs", "Garage",
    # floor 2
    "Upstairs hall", "Upstairs hall bath", "Upstairs MBR", "Upstairs MBR bath",
    "Upstairs MBR attic", "Upstairs front BR", "Upstairs back BR", "Top attic",
    # basement
    "eShop", "HVAC room", "Door room", "Storage room", "Server closet",
    "Basement hall", "Basement stairs", "Metal shop", "Woodshop", "Basement",
    # in the main panel
    "Main panel",
]


def split_area(label: str) -> tuple[str, str] | None:
    """Split a panel_label into (area, item) by its longest matching area, or None."""
    for area in sorted(AREAS, key=len, reverse=True):
        if label.startswith(area + " ") and label[len(area) + 1:].strip():
            return area, label[len(area) + 1:]
    return None


PROTECTION: set[str] = {"standard", "AFCI", "GFCI", "DFCI"}
RUN_TYPES: set[str] = {"power", "data", "security", "av"}
LAN_KINDS: set[str] = {"jack", "camera", "ap", "other"}
REQUIRED_PANELS: set[str] = {"Main", "G"}
# Breaker ID format per panel: main panel is unprefixed (9A, 1/3, 29B/31A),
# garage subpanel is G-prefixed (G6, G1/G3).
BREAKER_ID_RE: dict[str, re.Pattern[str]] = {
    "Main": re.compile(r"^\d+[AB]?(/\d+[AB]?)?$"),
    "G": re.compile(r"^G\d+(/G\d+)?$"),
}

Feature = dict[str, Any]


def load(data_dir: Path, name: str) -> list[Feature]:
    with open(data_dir / f"{name}.geojson") as f:
        return json.load(f)["features"]


def describe(feat: Feature) -> str:
    """Short human-readable identifier for a feature in error messages."""
    p: dict[str, Any] = feat["properties"]
    parts: list[str] = []
    for key in ("id", "circuit_id", "panel_label", "notes"):
        val = p.get(key)
        if val:
            parts.append(f"{key}={val!r}")
        if len(parts) == 2:
            break
    geom = feat.get("geometry")
    if geom and geom.get("type") == "Point":
        x, y = geom["coordinates"][:2]
        parts.append(f"@({x:.0f},{y:.0f})")
    if p.get("floor"):
        parts.append(f"floor={p['floor']}")
    return " ".join(parts) or "(no identifying fields)"


def is_empty_slot(breaker: Feature) -> bool:
    notes: Any = breaker["properties"].get("notes")
    return isinstance(notes, str) and notes.strip().lower() == EMPTY_SLOT


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit the data layers for internal consistency.")
    parser.add_argument(
        "--data-dir", type=Path, default=DATA_DIR,
        help=f"directory containing the *.geojson layers (default: {DATA_DIR})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args: argparse.Namespace = parse_args(argv)
    data_dir: Path = args.data_dir
    errors: dict[str, list[str]] = defaultdict(list)
    layers: dict[str, list[Feature]] = {
        name: load(data_dir, name) for name in ("breakers", "panels", "fixtures", "switches", "runs", "lan")
    }

    # ---- generic checks for every layer ----
    for name, feats in layers.items():
        for f in feats:
            p: dict[str, Any] = f["properties"]
            for k, v in p.items():
                if not isinstance(v, str):
                    continue
                if not v.strip():
                    errors[name].append(f"empty/whitespace-only value in '{k}' (use NULL): {describe(f)}")
                elif TODO_RE.search(v):
                    errors[name].append(f"unresolved TODO in '{k}': {describe(f)}")
            geom = f.get("geometry")
            if name == "breakers":
                if geom is not None:
                    errors[name].append(f"breakers must have no geometry: {describe(f)}")
            else:
                if geom is None:
                    errors[name].append(f"missing geometry: {describe(f)}")
            if name in FLOOR_LAYERS:
                if "floor" not in p:
                    errors[name].append(f"missing floor field: {describe(f)}")
                elif p["floor"] not in FLOORS:
                    errors[name].append(f"invalid floor {p['floor']!r}: {describe(f)}")

    # ---- panels ----
    panel_ids: set[str] = set()
    for f in layers["panels"]:
        pid = f["properties"].get("id")
        if pid in panel_ids:
            errors["panels"].append(f"duplicate panel id {pid!r}")
        panel_ids.add(pid)
    for missing in sorted(REQUIRED_PANELS - panel_ids):
        errors["panels"].append(f"required panel {missing!r} is missing")

    # ---- breakers ----
    breakers: dict[str, Feature] = {}
    for f in layers["breakers"]:
        p = f["properties"]
        cid: str | None = p.get("circuit_id")
        if not cid:
            errors["breakers"].append(f"breaker with no circuit_id: {describe(f)}")
            continue
        if cid in breakers:
            errors["breakers"].append(f"duplicate circuit_id {cid!r}")
        breakers[cid] = f
        panel: str | None = p.get("panel")
        if panel not in panel_ids:
            errors["breakers"].append(f"{cid}: panel {panel!r} is not in the panels layer")
        elif panel in BREAKER_ID_RE and not BREAKER_ID_RE[panel].match(cid):
            errors["breakers"].append(f"{cid}: circuit_id format doesn't match panel {panel!r}")
        if not is_empty_slot(f):
            amps: Any = p.get("amps")
            if not isinstance(amps, int) or isinstance(amps, bool):
                errors["breakers"].append(f"{cid}: amps must be an integer (got {p.get('amps')!r})")
            if p.get("protection") not in PROTECTION:
                errors["breakers"].append(
                    f"{cid}: protection {p.get('protection')!r} not one of {sorted(PROTECTION)}"
                )
        if not p.get("audited"):
            errors["breakers"].append(f"{cid}: no audited date")

    # ---- fixtures ----
    used: set[str] = set()
    for f in layers["fixtures"]:
        p = f["properties"]
        cid = p.get("circuit_id")
        ftype: str | None = p.get("type")
        if ftype not in FIXTURE_TYPES:
            errors["fixtures"].append(f"invalid type {ftype!r} (LAN items belong in lan): {describe(f)}")
        subtype: str | None = p.get("subtype")
        allowed: set[str] = FIXTURE_SUBTYPES.get(ftype or "", set())
        if subtype is None:
            if ftype == "outlet":
                errors["fixtures"].append(f"outlet missing subtype: {describe(f)}")
        elif subtype not in allowed:
            errors["fixtures"].append(
                f"subtype {subtype!r} not allowed for type {ftype!r} (allowed: {sorted(allowed) or 'NULL'}): {describe(f)}"
            )
        # Junction boxes are not described on the panel label: they must have none.
        if ftype == "junction":
            if p.get("panel_label"):
                errors["fixtures"].append(f"junction must not have a panel_label: {describe(f)}")
        elif not p.get("panel_label"):
            errors["fixtures"].append(f"missing panel_label: {describe(f)}")
        elif split_area(p["panel_label"]) is None:
            errors["fixtures"].append(
                f"panel_label {p['panel_label']!r} does not start with a known area (see AREAS): {describe(f)}"
            )
        if not cid:
            errors["fixtures"].append(f"missing circuit_id: {describe(f)}")
            continue
        used.add(cid)
        if cid not in breakers:
            errors["fixtures"].append(f"circuit_id {cid!r} not in breakers: {describe(f)}")
            continue
        bpanel: str | None = breakers[cid]["properties"].get("panel")
        expected_panel: str | None = None if bpanel == "Main" else bpanel
        if p.get("panel") != expected_panel:
            errors["fixtures"].append(
                f"panel {p.get('panel')!r} should be {expected_panel!r} for circuit {cid}: {describe(f)}"
            )
        expected_breaker: str = cid.replace("G", "") if bpanel == "G" else cid
        if p.get("breaker") != expected_breaker:
            errors["fixtures"].append(
                f"breaker {p.get('breaker')!r} should be {expected_breaker!r} for circuit {cid}: {describe(f)}"
            )

    # ---- switches ----
    for f in layers["switches"]:
        p = f["properties"]
        cid = p.get("circuit_id")
        if cid == "?":
            if not p.get("notes"):
                errors["switches"].append(f"unknown-circuit switch ('?') needs notes: {describe(f)}")
            continue
        if not cid or cid not in breakers:
            errors["switches"].append(f"circuit_id {cid!r} not in breakers: {describe(f)}")
        else:
            used.add(cid)

    # ---- lan ----
    lan_ids: set[str] = set()
    plates: dict[str, list[Feature]] = defaultdict(list)
    plates_at: dict[tuple[float, ...], set[str]] = defaultdict(set)
    for f in layers["lan"]:
        p = f["properties"]
        lid: str | None = p.get("id")
        if not lid:
            errors["lan"].append(f"missing id: {describe(f)}")
            continue
        if lid in lan_ids:
            errors["lan"].append(f"duplicate id {lid!r}")
        lan_ids.add(lid)
        kind: str | None = p.get("kind")
        if kind not in LAN_KINDS:
            errors["lan"].append(f"{lid}: kind {kind!r} not one of {sorted(LAN_KINDS)}")
        if kind == "jack":
            if not p.get("plate"):
                errors["lan"].append(f"{lid}: jack has no plate")
            else:
                plates[p["plate"]].append(f)
                if f.get("geometry"):
                    plates_at[tuple(f["geometry"]["coordinates"])].add(p["plate"])
        elif p.get("plate"):
            errors["lan"].append(f"{lid}: only jacks may have a plate (kind={kind!r})")
    for f in layers["lan"]:
        p = f["properties"]
        ref: str | None = p.get("connected_to")
        if ref and ref not in lan_ids:
            errors["lan"].append(f"{p.get('id')}: connected_to {ref!r} is not a lan id")
    for plate, feats in sorted(plates.items()):
        coords: set[tuple[float, ...]] = {
            tuple(f["geometry"]["coordinates"]) for f in feats if f.get("geometry")
        }
        floors: set[str | None] = {f["properties"].get("floor") for f in feats}
        if len(coords) > 1:
            errors["lan"].append(f"plate {plate!r}: jacks are not all at the same location")
        if len(floors) > 1:
            errors["lan"].append(f"plate {plate!r}: jacks are on different floors {sorted(map(str, floors))}")
    for xy, names in sorted(plates_at.items()):
        if len(names) > 1:
            x, y = xy[:2]
            errors["lan"].append(f"different plates {sorted(names)} at the same location ({x:.0f},{y:.0f})")

    # ---- runs ----
    for f in layers["runs"]:
        p = f["properties"]
        rtype: str | None = p.get("run_type")
        cid = p.get("circuit_id")
        if rtype not in RUN_TYPES:
            errors["runs"].append(f"invalid run_type {rtype!r}: {describe(f)}")
        elif rtype == "power":
            if not cid or cid not in breakers:
                errors["runs"].append(f"power run circuit_id {cid!r} not in breakers: {describe(f)}")
            else:
                used.add(cid)
        elif not cid or cid not in lan_ids:
            errors["runs"].append(f"{rtype} run circuit_id {cid!r} not a lan id: {describe(f)}")

    # ---- panels: subpanel feeds ----
    for f in layers["panels"]:
        p = f["properties"]
        cid = p.get("circuit_id")
        if cid:
            if cid not in breakers:
                errors["panels"].append(f"panel {p.get('id')!r} feed circuit {cid!r} not in breakers")
            else:
                used.add(cid)
                if breakers[cid]["properties"].get("panel") == p.get("id"):
                    errors["panels"].append(f"panel {p.get('id')!r} is fed from one of its own breakers")
        elif p.get("id") != "Main":
            errors["panels"].append(f"subpanel {p.get('id')!r} has no feed circuit_id")

    # ---- breakers with nothing on them ----
    for cid, f in breakers.items():
        if is_empty_slot(f):
            if cid in used:
                errors["breakers"].append(f"{cid}: marked {EMPTY_SLOT!r} but is referenced by other features")
        elif cid not in used:
            errors["breakers"].append(
                f"{cid}: nothing references this breaker (add features, or set notes to {EMPTY_SLOT!r})"
            )

    # ---- power_sensors (breakers, panels) ----
    sensor_owner: dict[str, str] = {}
    for layer, key in (("breakers", "circuit_id"), ("panels", "id")):
        for f in layers[layer]:
            p = f["properties"]
            value: Any = p.get("power_sensors")
            if value is None:
                continue
            owner = f"{layer} {p.get(key)!r}"
            if layer == "breakers" and is_empty_slot(f):
                errors[layer].append(f"{owner}: empty slot has power_sensors")
            for ent in (e for leg in str(value).split(",") for e in leg.split("|")):
                if not POWER_SENSOR_RE.fullmatch(ent):
                    errors[layer].append(
                        f"{owner}: power_sensors entry {ent!r} is not an entity ID like sensor.x_power "
                        "(legs comma-separated, renamed IDs joined by |, no spaces)"
                    )
                elif ent in sensor_owner:
                    errors[layer].append(f"{owner}: power sensor {ent} is already used by {sensor_owner[ent]}")
                else:
                    sensor_owner[ent] = owner

    total: int = sum(len(v) for v in errors.values())
    if not total:
        print("check_data: OK (all layers consistent)")
        return 0
    for layer in ("breakers", "panels", "fixtures", "switches", "runs", "lan"):
        if errors.get(layer):
            print(f"\n[{layer}] {len(errors[layer])} problem(s)")
            for e in errors[layer]:
                print(f"  - {e}")
    print(f"\ncheck_data: FAILED with {total} problem(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
