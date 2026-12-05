# house-electrical

Wiring diagrams for my house using [QGIS](https://qgis.org/). Currently using `4.4.0-Auckland` release.

See also: https://github.com/jantman/my-house

## Initial Setup

See [SETUP.md](SETUP.md).

## Data consistency check (required)

All data lives in the QGIS layers (GeoJSON in `data/`): there is no separate spreadsheet. After **any** change to the data or the project, run:

```bash
python scripts/check_data.py
```

It cross-checks breakers, panels, fixtures, switches, runs and lan (every `circuit_id` is a real breaker, every breaker is used, LAN plates are coherent, no `TODO` anywhere in any text field, no empty or whitespace-only strings, …) and exits non-zero on any problem. Fix everything it reports before committing.

Empty breaker slots: set the breaker's `notes` to exactly `empty slot` (case-insensitive). An empty slot may leave `amps`/`protection` NULL and must not be referenced by any feature. Every other breaker needs integer `amps` and a `protection`, and must be referenced by a fixture, switch, power run or panel feed, whatever its notes say.

To audit a different copy of the data (the pre-commit hook uses this to audit the staged files rather than the working tree):

```bash
python scripts/check_data.py --data-dir /path/to/data
```

A git pre-commit hook runs it automatically. Enable it once per clone:

```bash
git config core.hooksPath scripts/git-hooks
```

## 1) Layers and adding features

| Layer | Geometry | One feature per |
|---|---|---|
| `breakers` | none (attribute table only) | breaker / panel slot |
| `panels` | point | panel (`Main`, `G`) |
| `fixtures` | point | outlet, light, fan, junction box, furnace, hardwired appliance, in-panel equipment |
| `switches` | point | wall switch |
| `runs` | line | drawn wire/cable path |
| `lan` | point | network cable, placed at its far end |

`circuit_id` is the breaker ID and ties everything together. Main panel breakers are unprefixed (`14`, `9A`, `1/3` for a 2-pole); garage subpanel breakers are `G`-prefixed (`G6`, `G1/G3`). Floors are `basement | 1 | 2`.

### Add a breaker
1. Open the **breakers** attribute table → **Toggle Editing** → **Add Feature**.
2. Fill in `circuit_id`, `panel` (`Main` or `G`), `amps`, `protection` (`standard | AFCI | GFCI | DFCI`), `audited` (date you checked it), `notes` (exactly `empty slot` marks an unused slot; see above), and `power_sensors` if Home Assistant monitors it (see section 7).
3. Add the fixtures on it (below). A breaker with nothing on it must have a note saying why.

### Add a fixture (outlet, light, fan, junction box, furnace, appliance, equipment)
1. **fixtures** layer → **Toggle Editing** → **Add Point Feature**, click its location.
2. Attributes:
   - `type` = `outlet | light | fan | junction | furnace | appliance | equipment` (`appliance` = hardwired appliances such as the oven and microwave; `equipment` = things in/at a panel such as surge suppressors and energy monitors)
   - `subtype`: required for outlets (`duplex | gfci | quad | 14-50R`); fans may use `heater`; NULL for everything else
   - `floor`, `circuit_id`
   - `breaker` = the breaker number without the `G` prefix (`14`, `2/4` for `G2/G4`)
   - `panel` = `G` for garage subpanel circuits, otherwise NULL
   - `panel_label` = `<Area> <item>[ <qualifier>]`, e.g. "Kitchen counter outlets left of sink". The area must be one of `AREAS` in `scripts/check_data.py` (add new rooms there). The item is lowercase except proper nouns and codes; use a plural only when one label is shared by several fixtures. Every fixture except a junction needs one, and junctions must not have one. The panel door directory is generated from these.
   - `id`, `notes` (optional)

The two wing attics are on floor 2 and are drawn normally. Things in the top attic (above floor 2) go on the floor 2 map at their plan position, with `notes` = "in top attic".

### Add a switch
**switches** → **Add Point Feature**; `type` = `switch`, `subtype` = `spst | 3-way`, `floor`, `circuit_id` (`?` only if unknown, with a note explaining), `notes`.

### Add a network drop (lan)
One point per cable, at the cable's far end:
- `id` = cable ID (`D1-26`; extensions get a suffix, e.g. `D0-7B`)
- `kind` = `jack | camera | ap | other`
- `plate` (jacks only) = shared name for all jacks on one wall plate (e.g. `D1-26,D1-27`). Put every jack of a plate at **exactly the same point** (use snapping); the map draws one 1/2/4-port plate icon per plate.
- `floor`, `from` (usually `Main patch panel`), `location` (description of the far end), `length_ft`, `installed`, `cable_type`, `color`, `route`, `speed_test`, `notes`
- `connected_to` = the cable ID a device hangs off via a patch cord (e.g. an AP patched into a jack)

### Panels
**panels** → **Add Point Feature**; `id`, `location`, `floor`, `circuit_id` (the breaker feeding a subpanel, e.g. `5/7`; NULL for `Main`), `main_breaker_amps`, `slots`, `notes`, `power_sensors` (on `Main`: the whole-house power entity).

### Runs (wires/cable paths)
**runs** → **Add Line Feature**, digitize along walls; `run_type` = `power | data | security | av`, `floor`, `circuit_id` (breaker ID for power runs, lan cable `id` for data runs), `notes`.

## 2) Per-floor workflow
- Keep **one floorplan group visible at a time** while digitizing.
- Optionally filter each vector layer by `floor`:
  - Right-click layer → **Filter…** → `"floor" = '1'` (values: `basement`, `1`, `2`).

## 3) Filtering to a single circuit (multi-layer)
Two options:

**A) Built-in helper functions**
- Open **Plugins → Python Console**.
- In the console, type:
  ```python
  focus_circuit('14')      # show only breaker 14 on fixtures/switches/panels/runs
  focus_circuit('D1-5')    # or one lan cable / plate
  # ...when done
  clear_circuit_focus()
  ```
  (These functions are defined when you ran `scripts/apply_static_styles.py`. If you need them again, just re-run that script.)

**B) Layer filter (GUI)**
- Right-click each layer → **Filter…** → `"circuit_id" = '14'`.
- Clear later via the same dialog.

## 4) Tips
- **Snapping:** Project → Snapping Options → enable “Vertex and Segment”, tolerance ~10 px.
- **Tracing runs:** Enable the Trace Digitizing tool for smooth lines along walls.
- **Themes:** Save Map Themes per floor so you can switch views with one click (View → Panels → Map Themes).
- **Backups:** The GeoJSON in `data/` is the source of truth and is versioned in git.

## 5) Generate Circuit Listing CSV

To generate a CSV listing of all circuits with their panel labels:

```bash
python scripts/generate_circuit_csv.py
```

This outputs `exports/circuits.csv` with columns:
- `circuit_id`: The circuit identifier
- `panel_labels`: Comma-separated list of unique panel labels for devices on that circuit

Only electrical device types (`outlet`, `light`, `junction`, `fan`, `furnace`, `appliance`, `equipment`) are included, plus any panel with a `circuit_id` (e.g. the garage subpanel on `5/7`, labeled from its `notes`). You can optionally specify a different output path as an argument.

## 6) Print the Main Panel Door Directory

```bash
python scripts/generate_panel_label.py
```

Writes `exports/panel_label.pdf`: one US Letter page to trim to the 7.5" box and tape inside the main panel door. Odd slots are on the left and even on the right, in slot order. Each breaker's description groups its fixtures' `panel_label`s by area (junctions are left out), the footer shows the breaker `audited` date, and the font shrinks to fit one page. Run it from a clean, committed tree so the footer's git revision is accurate. Requires [reportlab](https://pypi.org/project/reportlab/) (Arch: `python-reportlab`).

## 7) Circuit Power Usage Report

```bash
PROMETHEUS_URL=http://your-prometheus:9090 python scripts/power_report.py
```

Writes `exports/circuit_power.csv` and `exports/circuit_power.pdf` (one 11x17 landscape page): one row per breaker, with power and current statistics over the last 30 days and the sustained peak (highest 1-minute average) over the last 365 days as a percentage of the breaker rating. The legend on the sheet defines each column. Data comes from Home Assistant's `hass_sensor_power_w` and `hass_sensor_current_a` metrics in Prometheus.

Which sensors belong to which breaker is the `power_sensors` field on `breakers`: Home Assistant entity IDs, comma-separated with no spaces, one per leg on a 2-pole breaker (`sensor.emporia_energy_dryer1_power,sensor.emporia_energy_dryer3_power`). List only sensors that measure the whole circuit. `power_sensors` on the `Main` panel gives the whole-house row. If an entity is renamed in Home Assistant, keep the old ID and add the new one joined by `|` (`sensor.servers31_power|sensor.servers31b_power`) so the year of history is kept. The report uses the higher of the two at each moment, because the old series can keep reporting for a few minutes after a rename.

Any minute where a circuit's power reads near zero while its current doesn't (an Emporia CT set to the wrong phase) uses current x 120 V instead, so history from before a CT fix stays usable; the Notes column gives the share of minutes estimated. Commit the outputs from a clean tree, as with the panel directory.

## 8) Generator Guide

```bash
PROMETHEUS_URL=http://your-prometheus:9090 python scripts/generate_generator_guide.py
```

Writes `docs/generator/guide.md` and `exports/generator_guide.pdf` (US Letter, kept with the main panel): which breakers to turn on when running on the generator, in order, and which to leave off. The plan itself is in the script; see [docs/generator/README.md](docs/generator/README.md).

## 9) Color Legend (static)
- Outlets/receptacles: **Red**
- Lights: **Yellow**
- LAN (plates, cameras, APs): **Blue**
- Switches: **Pink**
- Panels: **Orange**
- Junction boxes: **Green**
- In-panel equipment: **Gray**
- Furnaces: **Purple**
- Hardwired appliances: **Brown**
- Runs:
  - power: **Red**
  - data: **Blue**
  - security: **Yellow**
  - av: **Light blue**