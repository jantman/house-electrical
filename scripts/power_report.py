#!/usr/bin/env python3
"""
Per-circuit power usage report from the Home Assistant metrics in Prometheus.

For every breaker (Main, then the garage subpanel G) whose `power_sensors`
field lists Home Assistant power entities, queries Prometheus and reports,
over the last 30 days:

- Avg W: average power.
- Idle W: the circuit's standing load, taken as the 5th percentile.
- Active W: average power while the circuit is clearly above idle
  (more than idle + max(10 W, 10% of idle)).
- P95 W and Peak W: 95th percentile and highest reading.
- Device avg W: Emporia's own averaged value (Emporia channels only).
- Avg A and Peak A: current; the higher leg on a 2-pole breaker. Circuits
  whose sensors report no current use power / 120 V (marked ~).

plus, over the last 365 days, the highest 1-minute average power (the
sustained peak) and that peak as a percentage of the breaker's rating
(amps x 120 V, or 240 V for 2-pole).

`power_sensors` lists one entry per leg, comma-separated; an entry may list
the old and new IDs of an entity renamed in Home Assistant joined by "|"
(each leg uses the highest of its IDs at each moment, since the old series
can linger briefly after a rename). The legs are summed at each moment, so
peaks are peaks of the total, not sums of each leg's peak. Any minute (or
sample) where power reads under 20% of current x 120 V while that is above
50 W (the sign of an Emporia CT set to the wrong phase; idle electronics
alone can read low, hence the 50 W floor) uses current x 120 V instead, so a
circuit's history stays usable across a CT fix. Rows where that happened are
marked "est" with the share of loaded minutes affected. The Main panel's
`power_sensors` gives the whole-house row.

Writes exports/circuit_power.csv and exports/circuit_power.pdf (11x17
landscape). The Prometheus base URL comes from the PROMETHEUS_URL environment
variable, e.g. http://prometheus.example.com:9090.

Usage:
    PROMETHEUS_URL=... python scripts/power_report.py

Author: Jason Antman
Copyright 2026 Jason Antman
"""

import csv
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import TABLOID, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from generate_panel_label import GITHUB_URL, descriptions, git_rev, load

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
CSV_OUT: Path = PROJECT_DIR / "exports" / "circuit_power.csv"
PDF_OUT: Path = PROJECT_DIR / "exports" / "circuit_power.pdf"
WINDOW: str = "30d"
PEAK_WINDOW: str = "365d"
VOLTS: float = 120.0
ESTIMATE_RATIO: float = 0.2  # W / (A x 120 V) below this, with A x 120 V above ESTIMATE_MIN_VA => power reading is broken
ESTIMATE_MIN_VA: float = 50.0
ESTIMATE_NOTE_PCT: float = 1.0  # mark a row "est" when more than this % of loaded minutes were substituted
PANEL_ORDER: list[str] = ["Main", "G"]

COLUMNS: list[str] = [
    "Circuit", "Amps", "Description", "Avg W", "Idle W", "Active W", "P95 W", "Peak W",
    "Device avg W", "Avg A", "Peak A", "Sustained peak W (365d)", "% of rating", "Notes",
]


@dataclass
class Row:
    circuit: str
    amps: int | None
    description: str  # Paragraph markup
    legs: list[list[str]]  # per leg: entity IDs (old|new after a rename)
    poles: int = 1
    values: dict[str, float | None] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    power_1m: str = ""  # PromQL: the circuit's 1-minute average power, set by measure()


def prom(query: str, at: float) -> float | None:
    """Evaluate an instant query; the single scalar result, or None if empty."""
    base = os.environ["PROMETHEUS_URL"].rstrip("/")
    url = f"{base}/api/v1/query?" + urllib.parse.urlencode({"query": query, "time": at})
    with urllib.request.urlopen(url, timeout=600) as resp:
        data = json.load(resp)
    if data["status"] != "success":
        raise RuntimeError(f"{query}: {data}")
    result = data["data"]["result"]
    if not result:
        return None
    if len(result) > 1:
        raise RuntimeError(f"{query}: expected one series, got {len(result)}")
    value = float(result[0]["value"][1])
    return None if value != value else value  # NaN


def selector(metric: str, entities: list[str], inner: str = "{}") -> str:
    """One series per entity; max by entity drops duplicate series left by friendly_name changes.

    `inner` wraps the raw selector, e.g. "avg_over_time({}[1m])".
    """
    regex = "|".join(re.escape(e).replace("\\", "\\\\") for e in entities)
    return f'max by (entity) ({inner.format(metric + "{entity=~" + chr(34) + regex + chr(34) + "}")})'


def legs_sum(metric: str, legs: list[list[str]], inner: str = "{}") -> str:
    """Sum over legs of each leg's highest series (its IDs are one entity before/after a rename)."""
    parts = [
        f'label_replace(max({selector(metric, ids, inner)}), "leg", "{i}", "", "")' for i, ids in enumerate(legs)
    ]
    return "sum(" + " or ".join(parts) + ")"


def renamed(legs: list[list[str]], old: str, new: str) -> list[list[str]]:
    return [[e.removesuffix(old) + new for e in ids] for ids in legs]


def measure(row: Row, at: float) -> None:
    legs = row.legs
    sensors = [e for ids in legs for e in ids]
    current_legs = renamed(legs, "_power", "_current")
    currents = [e for ids in current_legs for e in ids]
    power = legs_sum("hass_sensor_power_w", legs)
    power_1m = legs_sum("hass_sensor_power_w", legs, "avg_over_time({}[1m])")
    estimated = False
    # Current sensors are used when every power sensor with data in the window
    # has a matching one (an entity renamed in HA leaves an old, stopped pair).
    n_power = prom(f"count({selector('hass_sensor_power_w', sensors, f'last_over_time({{}}[{WINDOW}])')})", at)
    n_current = prom(f"count({selector('hass_sensor_current_a', currents, f'last_over_time({{}}[{WINDOW}])')})", at)
    if n_power and n_current == n_power:
        current = f"max({selector('hass_sensor_current_a', currents)})"
        va = f"({legs_sum('hass_sensor_current_a', current_legs)} * {VOLTS})"
        va_1m = f"({legs_sum('hass_sensor_current_a', current_legs, 'avg_over_time({}[1m])')} * {VOLTS})"
        bad = f"(({power} < ({va} * {ESTIMATE_RATIO})) and ({va} > {ESTIMATE_MIN_VA}))"
        loaded = f"({va} > {ESTIMATE_MIN_VA})"
        pct: dict[str, float] = {}
        for window in (WINDOW, PEAK_WINDOW):
            n_bad = prom(f"count_over_time({bad}[{window}:1m])", at) or 0.0
            n_loaded = prom(f"count_over_time({loaded}[{window}:1m])", at) or 0.0
            pct[window] = 100 * n_bad / n_loaded if n_loaded else 0.0
        if max(pct.values()) > ESTIMATE_NOTE_PCT:
            estimated = pct[WINDOW] > ESTIMATE_NOTE_PCT
            row.notes.append(
                f"est: W = A x {VOLTS:.0f} V in {pct[WINDOW]:.0f}% ({WINDOW}) / {pct[PEAK_WINDOW]:.0f}% ({PEAK_WINDOW}) "
                "of loaded minutes where power read ~0 (CT phase)"
            )
        bad_1m = f"(({power_1m} < ({va_1m} * {ESTIMATE_RATIO})) and ({va_1m} > {ESTIMATE_MIN_VA}))"
        power = f"(({power} unless {bad}) or {va})"
        power_1m = f"(({power_1m} unless {bad_1m}) or {va_1m})"
    else:
        # 120 V per leg; 240 V for a single sensor covering both legs (the whole-house total)
        volts = VOLTS * 2 if row.poles == 2 and len(legs) == 1 else VOLTS
        current = f"(max({selector('hass_sensor_power_w', sensors)}) / {volts})"
        row.notes.append("~A = W / V (no current sensor)")

    v = row.values
    v["Avg W"] = prom(f"avg_over_time(({power})[{WINDOW}:1m])", at)
    v["Idle W"] = prom(f"quantile_over_time(0.05, ({power})[{WINDOW}:1m])", at)
    idle = v["Idle W"] or 0.0
    threshold = idle + max(10.0, 0.1 * idle)
    v["Active W"] = prom(f"avg_over_time((({power}) > {threshold})[{WINDOW}:1m])", at)
    v["P95 W"] = prom(f"quantile_over_time(0.95, ({power})[{WINDOW}:1m])", at)
    v["Peak W"] = prom(f"max_over_time(({power})[{WINDOW}:15s])", at)
    if not estimated and all("emporia_energy_" in s for s in sensors):
        avg_legs = renamed(legs, "_power", "_avg_power")
        v["Device avg W"] = prom(f"avg_over_time(({legs_sum('hass_sensor_power_w', avg_legs)})[{WINDOW}:1m])", at)
    v["Avg A"] = prom(f"avg_over_time(({current})[{WINDOW}:1m])", at)
    v["Peak A"] = prom(f"max_over_time(({current})[{WINDOW}:15s])", at)
    row.power_1m = power_1m
    v["Sustained peak W (365d)"] = prom(f"max_over_time(({power_1m})[{PEAK_WINDOW}:1m])", at)
    first = prom(f"min_over_time(timestamp({power})[{PEAK_WINDOW}:1h])", at)
    if first is not None and at - first > 0 and at - first < 360 * 86400:
        row.notes.append(f"data since {datetime.fromtimestamp(first):%Y-%m-%d}")
    if row.amps and v["Sustained peak W (365d)"] is not None:
        v["% of rating"] = 100 * v["Sustained peak W (365d)"] / (row.amps * VOLTS * row.poles)


def sort_key(b: dict[str, Any]) -> tuple[int, int, str]:
    m = re.match(r"G?(\d+)([AB]?)", b["circuit_id"])
    assert m, b["circuit_id"]
    return PANEL_ORDER.index(b["panel"]), int(m.group(1)), m.group(2)


def parse_sensors(value: str) -> list[list[str]]:
    return [leg.split("|") for leg in value.split(",")]


def build_rows() -> list[Row]:
    breakers = sorted(
        (b for b in load("breakers") if (b.get("notes") or "").strip().lower() != "empty slot"), key=sort_key
    )
    text = descriptions(breakers)
    rows: list[Row] = []
    for panel in load("panels"):
        if panel["id"] == "Main" and panel.get("power_sensors"):
            rows.append(Row("Total", panel.get("main_breaker_amps"), "<b>Whole house (service)</b>",
                            parse_sensors(panel["power_sensors"]), poles=2))
    for b in breakers:
        legs = parse_sensors(b["power_sensors"]) if b.get("power_sensors") else []
        poles = 2 if "/" in b["circuit_id"] else 1
        row = Row(b["circuit_id"], b.get("amps"), text[b["circuit_id"]], legs, poles)
        if not legs:
            row.notes.append("no sensor")
        rows.append(row)
    return rows


def fmt(col: str, value: float | None) -> str:
    if value is None:
        return ""
    if col in ("Avg A", "Peak A"):
        return f"{value:.1f}"
    return f"{value:.0f}"


def write_csv(rows: list[Row], path: Path) -> None:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for r in rows:
            plain = html.unescape(re.sub(r"<[^>]+>", "", r.description))
            w.writerow([r.circuit, r.amps or "", plain] + [fmt(c, r.values.get(c)) for c in COLUMNS[3:-1]]
                       + ["; ".join(r.notes)])


def write_pdf(rows: list[Row], path: Path, at: float, rev: str) -> None:
    page_w, page_h = landscape(TABLOID)
    margin = 0.4 * inch
    widths_in = [0.55, 0.45, 5.4, 0.55, 0.55, 0.6, 0.55, 0.6, 0.6, 0.5, 0.55, 0.8, 0.6, 2.0]
    widths = [w * inch for w in widths_in]
    avail_h = page_h - 2 * margin - 0.55 * inch - 0.5 * inch
    font_size = 9.0
    while True:
        body = ParagraphStyle("b", fontName="Helvetica", fontSize=font_size, leading=font_size * 1.15)
        head = ParagraphStyle("h", parent=body, fontName="Helvetica-Bold", alignment=1)
        num = ParagraphStyle("n", parent=body, alignment=2)
        data: list[list[Any]] = [[Paragraph(c, head) for c in COLUMNS]]
        grey = {"textColor": colors.grey}
        for r in rows:
            if not r.legs:
                body_r = ParagraphStyle("bg", parent=body, **grey)
                num_r = ParagraphStyle("ng", parent=num, **grey)
            else:
                body_r, num_r = body, num
            approx = "~" if any(n.startswith("~A") for n in r.notes) else ""
            est = "est " if any(n.startswith("est") for n in r.notes) else ""
            cells: list[Any] = [Paragraph(f"<b>{r.circuit}</b>", body_r), Paragraph(str(r.amps or ""), num_r),
                                Paragraph(r.description, body_r)]
            for c in COLUMNS[3:-1]:
                s = fmt(c, r.values.get(c))
                if s and c in ("Avg A", "Peak A"):
                    s = approx + s
                elif s and c.endswith("W") or s and c.startswith("Sustained"):
                    s = (est and "<i>") + s + (est and "</i>")
                cells.append(Paragraph(s, num_r))
            cells.append(Paragraph(html.escape("; ".join(r.notes)), body_r))
            data.append(cells)
        table = Table(data, colWidths=widths, repeatRows=1)
        style = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.black),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 1.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ("LEFTPADDING", (0, 0), (-1, -1), 2.5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2.5),
        ]
        pct_col = COLUMNS.index("% of rating")
        for i, r in enumerate(rows, start=1):
            pct = r.values.get("% of rating")
            if pct is not None and pct >= 80:
                style.append(("BACKGROUND", (pct_col, i), (pct_col, i), colors.mistyrose if pct < 100 else colors.salmon))
            if r.circuit == "Total":
                style.append(("BACKGROUND", (0, i), (-1, i), colors.whitesmoke))
        table.setStyle(TableStyle(style))
        th = table.wrap(sum(widths), avail_h)[1]
        if th <= avail_h or font_size <= 5:
            break
        font_size -= 0.25
    if th > avail_h:
        sys.exit(f"power report does not fit on one page even at {font_size}pt")

    c = Canvas(str(path), pagesize=(page_w, page_h))
    c.setTitle("Circuit power usage")
    x0 = (page_w - sum(widths)) / 2
    top = page_h - margin
    c.setFont("Helvetica-Bold", 16)
    c.drawString(x0, top - 0.3 * inch, "Circuit Power Usage")
    start = datetime.fromtimestamp(at - 30 * 86400)
    c.setFont("Helvetica", 9)
    c.drawRightString(x0 + sum(widths), top - 0.3 * inch,
                      f"30-day window {start:%Y-%m-%d} to {datetime.fromtimestamp(at):%Y-%m-%d}; "
                      "sustained peak over 365 days")
    table.drawOn(c, x0, top - 0.55 * inch - th)
    legend = (
        "Idle = 5th percentile. Active = average while above idle + max(10 W, 10%). "
        "Sustained peak = highest 1-minute average; % of rating = sustained peak / (amps x 120 V, x2 for 2-pole). "
        "2-pole: legs summed at each moment; amps = higher leg. ~ = current from W / 120 V. "
        "Italic = includes minutes estimated from current x 120 V (see Notes). Grey = no sensor. % of rating shaded at 80%+, darker at 100%+."
    )
    note = Paragraph(legend, ParagraphStyle("legend", fontName="Helvetica", fontSize=7.5, leading=9))
    note.wrap(sum(widths), inch)
    note.drawOn(c, x0, margin + 0.22 * inch)
    c.setFont("Helvetica", 7.5)
    c.drawString(x0, margin + 0.05 * inch,
                 f"Generated {datetime.now():%Y-%m-%d} from {GITHUB_URL} as of {rev}; "
                 "data from Home Assistant via Prometheus")
    c.showPage()
    c.save()
    print(f"Wrote {path} ({font_size}pt; table {th / inch:.1f}in of {avail_h / inch:.1f}in)")


def measure_all(at: float) -> list[Row]:
    rows = build_rows()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda r: measure(r, at), [r for r in rows if r.legs]))
    return rows


def sum_series(exprs: list[str]) -> str:
    """Sum label-less expressions at each moment, counting whichever have data."""
    parts = [f'label_replace({e}, "part", "{i}", "", "")' for i, e in enumerate(exprs)]
    return "sum(" + " or ".join(parts) + ")"


def main() -> None:
    if not os.environ.get("PROMETHEUS_URL"):
        sys.exit("set PROMETHEUS_URL to the Prometheus base URL")
    rev = git_rev()  # before writing outputs, which would make the tree dirty
    at = float(int(time.time()) // 60 * 60)
    rows = measure_all(at)
    CSV_OUT.parent.mkdir(parents=True, exist_ok=True)
    write_csv(rows, CSV_OUT)
    print(f"Wrote {CSV_OUT}")
    write_pdf(rows, PDF_OUT, at, rev)


if __name__ == "__main__":
    main()
