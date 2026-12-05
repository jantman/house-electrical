#!/usr/bin/env python3
"""
Generate the generator circuit enable guide from the plan below, the breaker
descriptions in data/ and the Home Assistant power history in Prometheus.

The plan (PHASES, OFF, the AC procedure) is the hand-maintained part: which
breakers to turn on, in what order, and which to leave off and why. Every
breaker in data/breakers.geojson that isn't an empty slot must be in exactly
one of PHASES or OFF, or the script exits with an error. Numbers come from
power_report.py's per-circuit measurements; the load after each phase is a
replay of the past year: the highest 1-minute total those circuits actually
drew together, plus the estimates for circuits without a sensor.

Writes docs/generator/guide.md and exports/generator_guide.pdf (US Letter).
The Prometheus base URL comes from the PROMETHEUS_URL environment variable.

Usage:
    PROMETHEUS_URL=... python scripts/generate_generator_guide.py

Author: Jason Antman
Copyright 2026 Jason Antman
"""

import html
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from generate_panel_label import GITHUB_URL, git_rev
from power_report import PEAK_WINDOW, WINDOW, Row, legs_sum, measure_all, prom, sum_series

PROJECT_DIR: Path = Path(__file__).resolve().parent.parent
MD_OUT: Path = PROJECT_DIR / "docs" / "generator" / "guide.md"
PDF_OUT: Path = PROJECT_DIR / "exports" / "generator_guide.pdf"

GENERATOR_RUNNING_W: int = 9500
GENERATOR_SURGE_W: int = 12000
TRANSFER_SWITCH_A: int = 40


@dataclass
class Step:
    circuit: str
    note: str = ""
    estimate_w: float | None = None  # for circuits without a sensor: assumed sustained peak
    feed: bool = False  # a subpanel feed: its sensor also sees loads left off, so it isn't counted


@dataclass
class Phase:
    title: str
    intro: str
    steps: list[Step]


PHASES: list[Phase] = [
    Phase("Phase 1: Motor loads", "Turn these on first, one at a time, while the generator has the most headroom: "
          "compressors and blowers draw several times their running power for a moment when they start. "
          "Wait for each to settle before the next.", [
              Step("9A", "kitchen fridge"),
              Step("16B", "basement fridge/freezer"),
              Step("5/7", "garage subpanel feed. First turn off every garage breaker except G8, and check the "
                   "garage AC unit is off.", feed=True),
              Step("G8", "chest freezer (the garage AC unit on this outlet stays off)", estimate_w=400),
              Step("23", "basement furnace"),
              Step("20", "upstairs furnace"),
          ]),
    Phase("Phase 2: Servers", "", [
        Step("31B", "turn off the camera recording server (the 2U ProLiant) first; it saves about 280 W"),
        Step("30/32", "energy monitor and surge suppressor; only matters once the servers are up and running",
             estimate_w=20),
    ]),
    Phase("Phase 3: Essential lights", "", [Step("24"), Step("22"), Step("25B")]),
    Phase("Phase 4: Secondary lights and outlets", "", [
        Step("21"), Step("26", estimate_w=300), Step("16A", estimate_w=300),
    ]),
    Phase("Phase 5: Convenience (last wave)", "Skip any of these if the generator is struggling.", [
        Step("14"), Step("29A"), Step("10"), Step("19B"), Step("28A"),
        Step("12", estimate_w=200), Step("17", estimate_w=200),
        Step("15A", "gas cooktop, ignitor only", estimate_w=100),
        Step("25A", estimate_w=100),
    ]),
]

OFF: list[tuple[str, str]] = [
    ("6/8", "see Running the AC on generator"),
    ("1/3", "convenience appliance"),
    ("2/4", "convenience appliance"),
    ("11A", "convenience appliance"),
    ("11B", "convenience appliance"),
    ("18", "convenience appliance"),
    ("9B", "summer only, high draw"),
    ("27", "open the door by hand"),
    ("15B", "not needed"),
    ("19A", "not needed"),
    ("13", "shop, not needed"),
    ("28B", "shop, not needed"),
    ("29B/31A", "shop, not needed"),
    ("G1/G3", "high draw"),
    ("G2/G4", "very high draw"),
    ("G6", "shop, not needed"),
    ("G7", "not needed"),
]

# Running the AC: these stay on, everything else is shed first.
AC_CIRCUIT: str = "6/8"
AC_NEEDS: list[str] = ["20", "23", "31B", "30/32"]
AC_THEN: list[str] = ["9A", "16B"]


def md_text(markup: str) -> str:
    return html.unescape(re.sub(r"</?b>", "**", markup))


def watts(value: float | None, estimate: bool = False) -> str:
    if value is None:
        return ""
    return f"{value:,.0f}" + (" est." if estimate else "")


def validate(rows: dict[str, Row]) -> list[str]:
    errors: list[str] = []
    on = [s.circuit for p in PHASES for s in p.steps]
    off = [c for c, _ in OFF]
    planned = on + off
    for c in sorted({c for c in planned if planned.count(c) > 1}):
        errors.append(f"{c} is in the plan more than once")
    for c in sorted(set(planned) - set(rows)):
        errors.append(f"{c} is in the plan but not a breaker (or is an empty slot)")
    for c in sorted(set(rows) - set(planned) - {"Total"}):
        errors.append(f"breaker {c} is in neither PHASES nor OFF")
    for p in PHASES:
        for s in p.steps:
            if s.circuit in rows and not rows[s.circuit].legs and s.estimate_w is None:
                errors.append(f"{s.circuit} has no sensor: give it an estimate_w")
    g_on = [c for c in on if c.startswith("G")]
    if g_on and ("5/7" not in on or on.index("5/7") > on.index(g_on[0])):
        errors.append("garage breakers are turned on before the garage feed 5/7")
    for c in AC_NEEDS + AC_THEN + [AC_CIRCUIT]:
        if c not in rows:
            errors.append(f"AC procedure circuit {c} is not a breaker")
    return errors


def counted(step: Step, rows: dict[str, Row]) -> tuple[str | None, float]:
    """(1-minute power expression, estimate) a step contributes to a replay."""
    if step.feed:
        return None, 0.0
    row = rows[step.circuit]
    if row.legs:
        return row.power_1m, 0.0
    return None, step.estimate_w or 0.0


def replay(exprs: list[str], at: float) -> tuple[float | None, float | None]:
    """(highest 1-minute total, average total) over PEAK_WINDOW."""
    total = sum_series(exprs)
    return (prom(f"max_over_time(({total})[{PEAK_WINDOW}:1m])", at),
            prom(f"avg_over_time(({total})[{PEAK_WINDOW}:1m])", at))


@dataclass
class Totals:
    peak: float
    average: float
    estimated: float


def compute_totals(rows: dict[str, Row], at: float) -> tuple[list[Totals], dict[str, float]]:
    jobs: list[tuple[list[str], float]] = []
    exprs: list[str] = []
    estimated = 0.0
    for p in PHASES:
        for s in p.steps:
            e, est = counted(s, rows)
            if e:
                exprs.append(e)
            estimated += est
        jobs.append((list(exprs), estimated))
    ac_steps = {s.circuit: s for p in PHASES for s in p.steps}
    ac_sets = {"needs": AC_NEEDS + [AC_CIRCUIT], "then": AC_NEEDS + [AC_CIRCUIT] + AC_THEN}
    ac_jobs: list[tuple[list[str], float]] = []
    for circuits in ac_sets.values():
        ex: list[str] = []
        est = 0.0
        for c in circuits:
            e, x = counted(ac_steps.get(c, Step(c)), rows)
            if e:
                ex.append(e)
            est += x
        ac_jobs.append((ex, est))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda j: replay(j[0], at), jobs + ac_jobs))
    totals = [Totals((r[0] or 0.0) + est, (r[1] or 0.0) + est, est) for r, (_, est) in zip(results, jobs)]
    ac = {name: (r[0] or 0.0) + est for name, r, (_, est) in zip(ac_sets, results[len(jobs):], ac_jobs)}
    surge = legs_sum("hass_sensor_power_w", rows[AC_CIRCUIT].legs)
    ac["surge"] = prom(f"max_over_time(({surge})[{PEAK_WINDOW}:15s])", at) or 0.0
    return totals, ac


# ---- document model: a list of ("h1"|"h2"|"p"|"table"|"bullets", payload) ----

Block = tuple[str, Any]


def build(rows: dict[str, Row], totals: list[Totals], ac: dict[str, float], rev: str) -> list[Block]:
    doc: list[Block] = []
    final = totals[-1]
    doc.append(("h1", "Generator Circuit Enable Guide"))
    doc.append(("p", f"Generator: <b>{GENERATOR_SURGE_W:,} W surge / {GENERATOR_RUNNING_W:,} W running</b>. "
                     f"Transfer switch: {TRANSFER_SWITCH_A} A max ({TRANSFER_SWITCH_A * 240:,} W at 240 V, "
                     f"{TRANSFER_SWITCH_A * 120:,} W per leg)."))
    doc.append(("p", f"With every phase below on, the highest 1-minute load those circuits drew together in the past "
                     f"year was <b>{final.peak:,.0f} W</b> (average {final.average:,.0f} W), leaving at least "
                     f"<b>{GENERATOR_RUNNING_W - final.peak:,.0f} W</b> of running capacity for space heaters "
                     f"(about 1,500 W each) and other plug-in loads."))
    doc.append(("p", "Turn breakers on in this order, one at a time. If the generator is overloaded, turn circuits "
                     "off in reverse order: motor loads (Phase 1) go off last and come back first."))
    order = 1
    for phase, tot in zip(PHASES, totals):
        doc.append(("h2", phase.title))
        if phase.intro:
            doc.append(("p", phase.intro))
        table = [["#", "Breaker", "Circuit", "Sustained peak W", "Typical on W", "Note"]]
        for s in phase.steps:
            r = rows[s.circuit]
            if s.feed:
                nums = ["", ""]
            elif r.legs:
                est = any(n.startswith("est") for n in r.notes)
                nums = [watts(r.values.get("Sustained peak W (365d)"), est), watts(r.values.get("Active W"), est)]
            else:
                nums = [watts(s.estimate_w, True), ""]
            table.append([str(order), s.circuit, r.description] + nums + [html.escape(s.note)])
            order += 1
        doc.append(("table", table))
        n = PHASES.index(phase) + 1
        doc.append(("p", f"<i>Load with {'phase 1' if n == 1 else f'phases 1–{n}'} on: highest 1-minute total in the past "
                         f"year {tot.peak:,.0f} W, average {tot.average:,.0f} W"
                         + (f" (includes {tot.estimated:,.0f} W estimated for circuits without a sensor)"
                            if tot.estimated else "") + ".</i>"))
    doc.append(("h2", "Leave off"))
    table = [["Breaker", "Circuit", "Sustained peak W", "Reason"]]
    for c, reason in OFF:
        r = rows[c]
        table.append([c, r.description, watts(r.values.get("Sustained peak W (365d)")), html.escape(reason)])
    doc.append(("table", table))
    need = ", ".join(AC_NEEDS)
    doc.append(("h2", "Running the AC on generator"))
    doc.append(("p", f"Only if it's really needed. The AC ({AC_CIRCUIT}) can't run without the furnaces and the servers, "
                     f"and its startup surge is the problem: the highest single reading in the past year was "
                     f"<b>{ac['surge']:,.0f} W</b>, against the generator's {GENERATOR_SURGE_W:,} W surge rating."))
    doc.append(("bullets", [
        f"Turn off everything except {need}.",
        f"Turn on {AC_CIRCUIT}. If the units can be started one at a time from their thermostats, do that.",
        "Once running, keep the AC running continuously (hold the thermostats below room temperature) so it "
        "doesn't keep restarting.",
        f"Then turn the fridges back on one at a time ({', '.join(AC_THEN)}). Leave everything else off.",
        f"Measured over the past year: {need} and the AC peaked at {ac['needs']:,.0f} W (1-minute); adding the "
        f"fridges, {ac['then']:,.0f} W. Both are under the {GENERATOR_RUNNING_W:,} W running rating.",
    ]))
    doc.append(("h2", "How these numbers are made"))
    doc.append(("p", f"Sustained peak is the highest 1-minute average over the past {PEAK_WINDOW}; typical on is the "
                     f"{WINDOW} average while the circuit is above its idle level. Phase loads replay the past year: the highest "
                     "1-minute total of the circuits on so far, which is what they actually drew together, not a sum "
                     "of separate peaks. \"est.\" marks circuits without a sensor (an assumed figure, counted in the "
                     "phase loads) or with readings estimated from current x 120 V. The garage feed 5/7 isn't counted, "
                     "since its sensor also sees the garage loads left off; G8's estimate stands in for it. "
                     "Leg balance isn't checked. See docs/generator/README.md."))
    doc.append(("footer", f"Generated {datetime.now():%Y-%m-%d} from {GITHUB_URL} as of {rev}; "
                          "data from Home Assistant via Prometheus"))
    return doc


def write_md(doc: list[Block], path: Path) -> None:
    out: list[str] = []
    for kind, payload in doc:
        if kind == "h1":
            out += [f"# {payload}", ""]
        elif kind == "h2":
            out += [f"## {payload}", ""]
        elif kind in ("p", "footer"):
            text = md_text(payload).replace("<i>", "*").replace("</i>", "*")
            out += [f"*{text}*" if kind == "footer" else text, ""]
        elif kind == "bullets":
            out += [f"- {md_text(b)}" for b in payload] + [""]
        elif kind == "table":
            header, *body = payload
            out.append("| " + " | ".join(header) + " |")
            out.append("|" + "|".join("---:" if h.endswith("W") or h == "#" else "---" for h in header) + "|")
            out += ["| " + " | ".join(md_text(c).replace("|", "/") for c in row) + " |" for row in body]
            out.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<!-- Generated by scripts/generate_generator_guide.py; edit the plan there, not this file. -->\n\n"
                    + "\n".join(out))


def write_pdf(doc: list[Block], path: Path) -> None:
    base = ParagraphStyle("p", fontName="Helvetica", fontSize=8, leading=9.8, spaceAfter=3)
    cell = ParagraphStyle("c", parent=base, fontSize=7, leading=8.4, spaceAfter=0)
    num = ParagraphStyle("n", parent=cell, alignment=2)
    head = ParagraphStyle("hd", parent=cell, fontName="Helvetica-Bold")
    h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=15, leading=18, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=10, leading=12, spaceBefore=4)
    width = letter[0] - inch
    footer = next(p for k, p in doc if k == "footer")
    story: list[Any] = []
    pending: list[Any] = []
    for kind, payload in doc:
        if kind == "h1":
            story.append(Paragraph(payload, h1))
        elif kind == "h2":
            pending = [Paragraph(payload, h2)]
            continue
        elif kind == "p":
            item = Paragraph(payload, base)
            story.append(KeepTogether(pending + [item]) if pending else item)
            pending = []
        elif kind == "bullets":
            items = [Paragraph(b, base, bulletText="•") for b in payload]
            story.append(KeepTogether(pending + items))
            pending = []
        elif kind == "table":
            header, *body = payload
            wide = len(header) == 6
            widths_in = [0.25, 0.5, 3.6, 0.65, 0.6, 1.9] if wide else [0.6, 3.6, 0.7, 2.6]
            scale = width / (sum(widths_in) * inch)
            cols = [w * inch * scale for w in widths_in]
            data = [[Paragraph(h, head) for h in header]]
            for row in body:
                data.append([Paragraph(c, num if header[i].endswith("W") or header[i] == "#" else cell)
                             for i, c in enumerate(row)])
            t = Table(data, colWidths=cols, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 2.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2.5),
            ]))
            story.append(KeepTogether(pending + [t, Spacer(1, 3)]))
            pending = []

    def on_page(canvas: Any, document: Any) -> None:
        canvas.setFont("Helvetica", 7)
        canvas.drawString(0.5 * inch, 0.3 * inch, footer)
        canvas.drawRightString(letter[0] - 0.5 * inch, 0.3 * inch, f"Page {document.page}")

    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                      topMargin=0.45 * inch, bottomMargin=0.5 * inch,
                      title="Generator Circuit Enable Guide").build(story, onFirstPage=on_page, onLaterPages=on_page)


def main() -> None:
    if not os.environ.get("PROMETHEUS_URL"):
        sys.exit("set PROMETHEUS_URL to the Prometheus base URL")
    rev = git_rev()  # before writing outputs, which would make the tree dirty
    at = float(int(time.time()) // 60 * 60)
    rows = {r.circuit: r for r in measure_all(at)}
    errors = validate(rows)
    if errors:
        sys.exit("generator plan problems:\n  " + "\n  ".join(errors))
    totals, ac = compute_totals(rows, at)
    doc = build(rows, totals, ac, rev)
    write_md(doc, MD_OUT)
    print(f"Wrote {MD_OUT}")
    write_pdf(doc, PDF_OUT)
    print(f"Wrote {PDF_OUT}")


if __name__ == "__main__":
    main()
