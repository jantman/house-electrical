#!/usr/bin/env python3
"""
Generate the printable circuit directory for the inside of the main panel door.

Reads breakers, fixtures and panels from data/ and writes a one-page US Letter
PDF, laid out to be trimmed to 7.5" wide (the trim box is drawn on the page).
Odd slots are listed in the left column and even slots in the right, in slot
order. Each breaker's description is generated from its fixtures' panel_labels
grouped by area ("Kitchen: light, outlets; Exterior patio door light"), plus any
subpanel it feeds. Junction boxes are left out. The footer shows the breaker
audit date and the git revision the sheet was generated from.

Usage:
    python scripts/generate_panel_label.py [output.pdf]

Writes exports/panel_label.pdf by default.

Author: Jason Antman
Copyright 2026 Jason Antman
"""

import html
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from check_data import AREAS, split_area

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = PROJECT_DIR / "data"
DEFAULT_OUTPUT: Path = PROJECT_DIR / "exports" / "panel_label.pdf"
GITHUB_URL: str = "https://github.com/jantman/house-electrical"
PANEL: str = "Main"

PAGE_W, PAGE_H = letter
TRIM_W: float = 7.5 * inch
MARGIN_X: float = (PAGE_W - TRIM_W) / 2
INNER_PAD: float = 0.1 * inch  # between trim box and content
COL_GAP: float = 0.15 * inch
TOP: float = PAGE_H - 0.4 * inch
BOTTOM: float = 0.4 * inch
TITLE_H: float = 0.45 * inch
FOOTER_H: float = 0.3 * inch
SLOT_COL_W: float = 0.7 * inch


def load(name: str) -> list[dict[str, Any]]:
    with open(DATA_DIR / f"{name}.geojson") as f:
        return [feat["properties"] for feat in json.load(f)["features"]]


def slot_key(circuit_id: str) -> tuple[int, str]:
    """(first slot number, tandem letter) for a main panel ID like 29B/31A."""
    m = re.match(r"(\d+)([AB]?)", circuit_id)
    assert m, circuit_id
    return int(m.group(1)), m.group(2)


def describe(labels: set[str]) -> str:
    """Group panel_labels by area in AREAS order: 'Area: item, item; Area item'.

    Returns reportlab Paragraph markup with the area names in bold.
    """
    groups: dict[str, set[str]] = defaultdict(set)
    for label in labels:
        split = split_area(label)
        assert split, f"panel_label without a known area: {label!r} (run check_data.py)"
        groups[split[0]].add(split[1])
    parts: list[str] = []
    for area in sorted(groups, key=AREAS.index):
        items = sorted(groups[area], key=str.lower)
        name = f"<b>{html.escape(area)}</b>"
        text = html.escape(", ".join(items))
        parts.append(f"{name} {text}" if len(items) == 1 else f"{name}: {text}")
    return "; ".join(parts)


def git_rev() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_DIR).decode().strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=PROJECT_DIR).strip()
        return sha + (" +dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def descriptions(breakers: list[dict[str, Any]]) -> dict[str, str]:
    """Paragraph markup describing each breaker: subpanels it feeds, then its fixtures by area."""
    labels: dict[str, set[str]] = defaultdict(set)
    for fx in load("fixtures"):
        if fx.get("type") != "junction" and fx.get("panel_label") and fx.get("circuit_id"):
            labels[fx["circuit_id"]].add(fx["panel_label"])
    feeds: dict[str, list[str]] = defaultdict(list)
    for panel in load("panels"):
        if panel.get("circuit_id"):
            feeds[panel["circuit_id"]].append(html.escape(panel.get("notes") or f"Subpanel {panel['id']}"))
    out: dict[str, str] = {}
    for b in breakers:
        cid: str = b["circuit_id"]
        if (b.get("notes") or "").strip().lower() == "empty slot":
            out[cid] = "(empty)"
        else:
            out[cid] = "; ".join(feeds[cid] + ([describe(labels[cid])] if labels[cid] else []))
    return out


def build_rows() -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[str]]:
    breakers = [b for b in load("breakers") if b["panel"] == PANEL]
    text = descriptions(breakers)
    odd: list[tuple[str, str]] = []
    even: list[tuple[str, str]] = []
    for b in sorted(breakers, key=lambda b: slot_key(b["circuit_id"])):
        cid: str = b["circuit_id"]
        (odd if slot_key(cid)[0] % 2 else even).append((cid, text[cid]))
    audited = sorted({b["audited"] for b in breakers if b.get("audited")})
    return odd, even, audited


def column_table(rows: list[tuple[str, str]], width: float, font_size: float, slot_right: bool) -> Table:
    style = ParagraphStyle("desc", fontName="Helvetica", fontSize=font_size, leading=font_size * 1.2)
    slot_style = ParagraphStyle(
        "slot", fontName="Helvetica-Bold", fontSize=font_size + 1, leading=(font_size + 1) * 1.2,
        alignment=2 if slot_right else 0,
    )
    desc_w = width - SLOT_COL_W
    data = []
    for cid, text in rows:
        slot = Paragraph(cid, slot_style)
        desc = Paragraph(text, style)
        data.append([desc, slot] if slot_right else [slot, desc])
    widths = [desc_w, SLOT_COL_W] if slot_right else [SLOT_COL_W, desc_w]
    table = Table(data, colWidths=widths)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def main(output: Path) -> None:
    odd, even, audited = build_rows()
    col_w = (TRIM_W - 2 * INNER_PAD - COL_GAP) / 2
    avail_h = TOP - BOTTOM - TITLE_H - FOOTER_H

    # Largest font size (in 0.25pt steps) at which both columns fit on the page.
    font_size = 11.0
    while True:
        left = column_table(odd, col_w, font_size, slot_right=False)
        right = column_table(even, col_w, font_size, slot_right=True)
        lh = left.wrap(col_w, avail_h)[1]
        rh = right.wrap(col_w, avail_h)[1]
        if max(lh, rh) <= avail_h or font_size <= 6:
            break
        font_size -= 0.25
    if max(lh, rh) > avail_h:
        sys.exit(f"panel label does not fit on one page even at {font_size}pt")

    output.parent.mkdir(parents=True, exist_ok=True)
    c = Canvas(str(output), pagesize=letter)
    c.setTitle("Main panel circuit directory")
    # trim box
    c.setLineWidth(0.4)
    c.setStrokeColor(colors.grey)
    c.rect(MARGIN_X, BOTTOM - 0.15 * inch, TRIM_W, TOP - BOTTOM + 0.3 * inch)

    x0 = MARGIN_X + INNER_PAD
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(x0, TOP - 0.25 * inch, "Main Panel Circuit Directory")
    c.setFont("Helvetica", 9)
    c.drawRightString(x0 + TRIM_W - 2 * INNER_PAD, TOP - 0.25 * inch, "Odd slots left, even slots right")

    table_top = TOP - TITLE_H
    left.drawOn(c, x0, table_top - lh)
    right.drawOn(c, x0 + col_w + COL_GAP, table_top - rh)

    audit_text = audited[0] if len(audited) == 1 else f"{audited[0]} to {audited[-1]}" if audited else "never"
    c.setFont("Helvetica", 7.5)
    c.drawString(x0, BOTTOM + 0.05 * inch, f"Breakers audited {audit_text}")
    c.drawRightString(
        x0 + TRIM_W - 2 * INNER_PAD, BOTTOM + 0.05 * inch,
        f"Generated {datetime.now():%Y-%m-%d} from {GITHUB_URL} as of {git_rev()}",
    )
    c.showPage()
    c.save()
    print(f"Wrote {output} ({font_size}pt; columns {lh / inch:.1f}in / {rh / inch:.1f}in of {avail_h / inch:.1f}in)")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT)
