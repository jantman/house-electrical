# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a QGIS-based electrical wiring documentation project for a house. It uses GeoJSON data layers overlaid on floor plan images to document electrical fixtures, switches, panels, and cable runs.

**QGIS Version:** 4.4.x (Auckland release).

## MUST: run the data audit

After ANY change to `data/`, the QGIS project, or scripts that touch data, run `python scripts/check_data.py` and make it pass before committing. Never commit with failing checks (do not use `--no-verify`) unless Jason explicitly asks. The pre-commit hook (`git config core.hooksPath scripts/git-hooks`) enforces this.

The QGIS layers are the single source of truth. The Google Drive spreadsheet's ElectricalCircuits data (amps, protection) now lives in the `breakers` layer and its LAN data in the `lan` layer; breaker descriptions are generated from fixture `panel_label` (`generate_circuit_csv.py`, `generate_panel_label.py`), and per-circuit power usage comes from Home Assistant via Prometheus (`power_report.py`, mapped by `breakers.power_sensors`). Its Rack and AlarmDevices tabs are intentionally not tracked here. Every new breaker, fixture or network drop is added as features here, nowhere else.

`check_data.py` rules worth knowing:
- A breaker whose `notes` is exactly `empty slot` (case-insensitive) is an empty slot: `amps`/`protection` may be NULL and nothing may reference it. Every other breaker needs integer `amps` and a `protection` and must be referenced (fixture, switch, power run, or panel feed), regardless of notes.
- Junctions must have no `panel_label`; every other fixture must have one, formatted `<Area> <item>[ <qualifier>]` with Area from `AREAS` in `check_data.py`.
- Fixture `subtype` (exact case): outlets require `duplex`/`gfci`/`quad`/`14-50R`; fans may use `heater`; every other type must be NULL.
- `power_sensors` (breakers, panels): NULL or comma-separated `sensor.*` entity IDs (one per leg; an entity's old and new IDs after a rename joined by `|`), no spaces, each used once; not on empty slots.
- `TODO` anywhere in any text field, and empty or whitespace-only strings, are errors.
- `--data-dir PATH` audits another copy of the layers; the pre-commit hook uses it to audit the staged files (via `git checkout-index`), not the working tree.

## Architecture

### Data Layer (GeoJSON files in `data/`)
- `breakers.geojson` - One row per breaker/slot, no geometry: `circuit_id`, `panel`, `amps`, `protection` (standard/AFCI/GFCI/DFCI), `audited`, `notes`, `power_sensors` (HA power entity IDs: one per leg, comma-separated; `old|new` after a rename)
- `panels.geojson` - Panels (`Main`, garage subpanel `G`); `circuit_id` = feeding breaker, `main_breaker_amps`, `slots`, `power_sensors` (Main: whole-house entity)
- `fixtures.geojson` - Outlets, lights, fans, junction boxes, furnaces, hardwired `appliance`s, in-panel `equipment`
- `switches.geojson` - Wall switches (SPST, 3-way)
- `runs.geojson` - Drawn wire/cable paths (power runs → breaker `circuit_id`; data runs → lan `id`)
- `lan.geojson` - One point per network cable at its far end (`kind` jack/camera/ap/other); jacks on one wall plate share a `plate` value and identical coordinates
- `rooms.geojson` - Unused (not in the project)

### Key Attributes
- **circuit_id**: Breaker ID linking fixtures/switches/runs/panels to `breakers`. Main panel IDs are unprefixed (`14`, `9A`, `1/3` = 2-pole, A/B = tandem halves); garage subpanel IDs are `G`-prefixed (`G6`, `G1/G3`). The ID encodes the physical slot position.
- **breaker** (fixtures): the ID without the `G` prefix; **panel** (fixtures): `G` for garage circuits, NULL for Main
- **panel_label** (fixtures): `<Area> <item>[ <qualifier>]` (e.g. "Kitchen counter outlets left of sink"); Area must be in `AREAS` in `check_data.py`; item lowercase except proper nouns/codes; plural only when one label is shared by several fixtures. Every fixture except a junction needs one; junctions must not have one
- **floor**: Values are `basement`, `1`, `2` (the two wing attics are on floor 2; items in the top attic above floor 2 go on the floor 2 map at their plan position, noted "in top attic")
- **type/subtype**: fixtures type is outlet/light/fan/junction/furnace/appliance/equipment

### Scripts
**PyQGIS (run in QGIS Python Console):**
- `scripts/apply_static_styles.py` - Applies symbology and colors; defines `focus_circuit()` and `clear_circuit_focus()` helper functions
- `scripts/generate_maps.py` - Exports per-floor PDFs to `exports/`
- `scripts/ensure_fields.py` - Adds missing fields to layers
- `scripts/recreate_layers.py` - Recreates vector layers from GeoJSON

**Standalone Python:**
- `scripts/check_data.py` - Mandatory consistency audit across all layers (see above)
- `scripts/generate_circuit_csv.py` - Generates CSV of circuits with panel labels from fixtures and subpanels
- `scripts/generate_panel_label.py` - Generates the main panel door directory PDF (reportlab), grouping fixture labels by area
- `scripts/power_report.py` - Per-circuit power usage CSV and 11x17 PDF from Prometheus (`PROMETHEUS_URL` env var; never commit the URL, the repo is public)
- `scripts/generate_generator_guide.py` - Generator circuit enable guide (`docs/generator/guide.md` + `exports/generator_guide.pdf`); the plan (`PHASES`, `OFF`, AC procedure) lives in the script and must cover every breaker. See `docs/generator/README.md`

### Icons
SVG electrical symbols are stored in `DOTqgis/icons/`. Path configured via `ICON_DIR` in `apply_static_styles.py`.

## Common Operations

### Export floor plan PDFs
In QGIS Python Console:
```python
exec(compile(Path('/home/jantman/GIT/house-electrical/scripts/generate_maps.py').read_text(), 'generate_maps.py', 'exec'))
```
Outputs to `exports/floor_basement.pdf`, `exports/floor_1.pdf`, `exports/floor_2.pdf`, `exports/legend.pdf`

### Generate circuit listing CSV
```bash
python scripts/generate_circuit_csv.py
```
Outputs `exports/circuits.csv` with circuit_id and associated panel_labels (fixture types outlet, light, junction, fan, furnace, appliance and equipment, plus subpanels fed from a circuit).

### Generate the main panel door directory
```bash
python scripts/generate_panel_label.py
```
Outputs `exports/panel_label.pdf` (US Letter, trim to 7.5" wide). Generate from a clean committed tree; the footer records the git revision.

### Generate the circuit power usage report
```bash
PROMETHEUS_URL=... python scripts/power_report.py
```
Outputs `exports/circuit_power.csv` and `exports/circuit_power.pdf` (11x17 landscape). Generate from a clean committed tree.

### Apply/reapply styles
In QGIS Python Console, run `scripts/apply_static_styles.py`

### Filter to a single circuit
```python
focus_circuit('14')      # Show only breaker 14 (or a lan cable/plate id, e.g. 'D1-5')
clear_circuit_focus()    # Clear filter
```

### Reset layers after issues
1. Delete panels, fixtures, switches, runs, lan, breakers layers (note: `recreate_layers.py` overwrites the GeoJSON with empty seeded layers; restore data from git)
2. Run `scripts/recreate_layers.py`
3. Run `scripts/apply_static_styles.py`

## Color Scheme
- Outlets: Red (#d32f2f)
- Lights: Yellow (#fdd835)
- LAN plates/cameras/APs: Blue (#1976d2)
- Switches: Pink (#ec407a)
- Panels: Orange (#fb8c00)
- Junction boxes: Green (#43a047)
- In-panel equipment: Gray (#757575)
- Furnaces: Purple (#8e24aa)
- Hardwired appliances: Brown (#6d4c41)
- Runs: power=Red, data=Blue, security=Yellow, av=Light blue
